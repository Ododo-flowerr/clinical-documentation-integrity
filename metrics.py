"""Calculate every measure from the saved demonstration state."""

from dataclasses import dataclass

import pandas as pd

import corrective_actions
import database
from rules_engine import PASS, POTENTIAL_FLAG

MINIMUM_COMPARABLE_RECORDS = 150
MINIMUM_REPEATS = 2
CLEARED_DISPOSITIONS = (database.DISMISSED, database.NOT_APPLICABLE)
FINAL_DISPOSITIONS = (database.CONFIRMED, *CLEARED_DISPOSITIONS)


@dataclass(frozen=True)
class Measure:
    """A rate that always carries its numerator and denominator."""

    name: str
    numerator: int
    denominator: int
    definition: str

    @property
    def rate(self):
        if self.denominator == 0:
            return None
        return self.numerator / self.denominator * 100


@dataclass(frozen=True)
class State:
    """The saved checks, flags with reviews, and actions."""

    checks: pd.DataFrame
    flags: pd.DataFrame
    actions: pd.DataFrame


def load_state(connection, provider_id=None):
    """Read the current state for one provider, or for both."""
    condition, parameters = "", ()
    if provider_id:
        condition, parameters = " WHERE provider_id = ?", (provider_id,)
    checks = pd.read_sql_query(
        "SELECT encounter_id, rule_id, outcome, provider_id, period_id, "
        "service_type FROM check_results JOIN encounters USING (encounter_id)"
        + condition,
        connection,
        params=parameters,
    )
    flags = pd.read_sql_query(
        "SELECT flag_id, encounter_id, rule_id, current_disposition, due_at, "
        "reviewed_at, provider_id, period_id, service_type "
        "FROM flags JOIN reviews USING (flag_id) "
        "JOIN encounters USING (encounter_id)" + condition,
        connection,
        params=parameters,
    )
    actions = pd.read_sql_query(
        "SELECT actions.*, provider_id FROM actions "
        "JOIN flags ON confirmed_flag_id = flag_id "
        "JOIN encounters USING (encounter_id)" + condition,
        connection,
        params=parameters,
    )
    return State(checks, flags, actions)


def select_evaluated(checks):
    """Keep checks that applied and gave a result."""
    return checks[checks["outcome"].isin([PASS, POTENTIAL_FLAG])]


def calculate_review_measures(state, period_ids):
    """Measures based on the service period of each encounter."""
    checks = select_evaluated(state.checks)
    checks = checks[checks["period_id"].isin(period_ids)]
    flags = state.flags[state.flags["period_id"].isin(period_ids)]
    dispositions = flags["current_disposition"]
    eligible_encounters = set(checks["encounter_id"])
    confirmed_count = int((dispositions == database.CONFIRMED).sum())
    cleared_count = int(dispositions.isin(CLEARED_DISPOSITIONS).sum())
    # An undecided flag means the record is not yet known to be complete.
    incomplete_encounters = set(
        flags.loc[~dispositions.isin(CLEARED_DISPOSITIONS), "encounter_id"]
    )
    return [
        Measure(
            "Confirmed deficiency rate",
            confirmed_count,
            len(eligible_encounters),
            "Confirmed findings per 100 eligible records. One record can "
            "have more than one finding.",
        ),
        Measure(
            "False alert rate",
            cleared_count,
            int(dispositions.isin(FINAL_DISPOSITIONS).sum()),
            "Flags dismissed or ruled not applicable, out of flags with a "
            "final decision.",
        ),
        Measure(
            "Record completeness",
            len(eligible_encounters - incomplete_encounters),
            len(eligible_encounters),
            "Eligible records where every check passed or its flag was "
            "cleared by a reviewer.",
        ),
    ]


def calculate_timeliness_measures(state, start_date, end_date):
    """Measures based on what was due inside a reporting window."""
    reviews = state.flags[state.flags["due_at"].between(start_date, end_date)]
    is_on_time = reviews["reviewed_at"].notna() & (
        reviews["reviewed_at"] <= reviews["due_at"]
    )
    actions = state.actions
    due_actions = actions[
        (actions["assigned_at"] >= start_date)
        & actions["due_at"].between(start_date, end_date)
    ]
    is_closed = (
        due_actions["status"] == corrective_actions.VERIFIED_CLOSED
    ) & (due_actions["verified_at"] <= end_date)
    return [
        Measure(
            "Timely review rate",
            int(is_on_time.sum()),
            len(reviews),
            "Reviews finished by their due date, out of all reviews due in "
            "the window. Overdue reviews stay in the denominator.",
        ),
        Measure(
            "Verified closure rate",
            int(is_closed.sum()),
            len(due_actions),
            "Actions verified closed by the end of the window, out of "
            "actions both assigned and due in the window.",
        ),
    ]


def calculate_median_closure_days(state, start_date, end_date):
    """Return median days from assignment to closure, and the case count."""
    actions = state.actions
    closed = actions[
        (actions["status"] == corrective_actions.VERIFIED_CLOSED)
        & actions["verified_at"].between(start_date, end_date)
    ]
    if closed.empty:
        return None, 0
    elapsed = pd.to_datetime(closed["verified_at"]) - pd.to_datetime(
        closed["assigned_at"]
    )
    return float(elapsed.dt.days.median()), len(closed)


def compare_periods(state):
    """Compare targeted deficiency rates for the same rule and service."""
    group_fields = ["rule_id", "provider_id", "service_type"]
    eligible = (
        select_evaluated(state.checks)
        .groupby([*group_fields, "period_id"])["encounter_id"]
        .nunique()
        .unstack("period_id", fill_value=0)
        .reindex(columns=["P1", "P2"], fill_value=0)
    )
    confirmed = (
        state.flags[state.flags["current_disposition"] == database.CONFIRMED]
        .groupby([*group_fields, "period_id"])["encounter_id"]
        .nunique()
        .unstack("period_id", fill_value=0)
        .reindex(index=eligible.index, columns=["P1", "P2"], fill_value=0)
    )
    comparison = pd.DataFrame(
        {
            "confirmed_p1": confirmed["P1"],
            "eligible_p1": eligible["P1"],
            "confirmed_p2": confirmed["P2"],
            "eligible_p2": eligible["P2"],
        }
    )
    has_enough_records = (
        comparison[["eligible_p1", "eligible_p2"]] >= MINIMUM_COMPARABLE_RECORDS
    ).all(axis=1)
    comparison = comparison[has_enough_records].reset_index()
    for period_name in ("p1", "p2"):
        comparison[f"rate_{period_name}"] = (
            comparison[f"confirmed_{period_name}"]
            / comparison[f"eligible_{period_name}"]
            * 100
        )
    comparison["change"] = comparison["rate_p2"] - comparison["rate_p1"]
    return comparison


def find_repeats(state):
    """List confirmed findings that recur for a rule, provider and service."""
    confirmed = state.flags[
        state.flags["current_disposition"] == database.CONFIRMED
    ]
    repeats = (
        confirmed.groupby(
            ["rule_id", "provider_id", "service_type", "period_id"]
        )
        .size()
        .unstack("period_id", fill_value=0)
        .reindex(columns=["P1", "P2"], fill_value=0)
        .rename(columns={"P1": "period_1", "P2": "period_2"})
    )
    repeats["total"] = repeats["period_1"] + repeats["period_2"]
    repeats = repeats[repeats["total"] >= MINIMUM_REPEATS].reset_index()
    repeats["in_both_periods"] = (repeats["period_1"] > 0) & (
        repeats["period_2"] > 0
    )
    repeats.columns.name = None
    return repeats.sort_values(
        ["total", "rule_id"], ascending=[False, True], ignore_index=True
    )


def build_summary(measures, median_days, closed_count, scope, data_label):
    """Lay the measures out as a table that can be exported."""
    rows = [
        {
            "measure": measure.name,
            "value": None if measure.rate is None else round(measure.rate, 1),
            "unit": (
                "per 100 records"
                if measure.name == "Confirmed deficiency rate"
                else "percent"
            ),
            "numerator": measure.numerator,
            "denominator": measure.denominator,
            "definition": measure.definition,
        }
        for measure in measures
    ]
    rows.append(
        {
            "measure": "Median time to verified closure",
            "value": median_days,
            "unit": "days",
            "numerator": None,
            "denominator": closed_count,
            "definition": "Median days from assignment to verified closure, "
            "for actions closed in the window. The denominator is the number "
            "of closed actions.",
        }
    )
    summary = pd.DataFrame(rows).astype(
        {"numerator": "Int64", "denominator": "Int64"}
    )
    summary.insert(0, "scope", scope)
    summary["data_label"] = data_label
    return summary
