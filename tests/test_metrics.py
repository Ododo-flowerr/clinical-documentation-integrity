"""Check each measure against small cases and an independent count."""

from contextlib import closing
from datetime import date

import pytest

import corrective_actions
import database
import example_reviews
import metrics
from generate_data import PROJECT_ROOT, load_config
from rules_engine import load_rows

PERIOD_IDS = ["P1", "P2"]
WINDOW = ("2026-05-01", "2026-10-31")


@pytest.fixture
def connection(tmp_path):
    with closing(database.connect(tmp_path / "test.db")) as open_connection:
        database.reset_demonstration(open_connection)
        yield open_connection


@pytest.fixture
def example_connection(connection):
    example_reviews.load_example_reviews(connection)
    return connection


def decide(connection, flag_id, decision, decided_on=date(2026, 7, 20)):
    database.record_decision(
        connection, flag_id, "Reviewer 1", decision, "Checked", decided_on
    )


def read_measures(connection):
    state = metrics.load_state(connection)
    return {
        measure.name: measure
        for measure in [
            *metrics.calculate_review_measures(state, PERIOD_IDS),
            *metrics.calculate_timeliness_measures(state, *WINDOW),
        ]
    }


def count(connection, query, *parameters):
    return connection.execute(query, parameters).fetchone()[0]


def test_unreviewed_flags_are_not_confirmed_deficiencies(connection):
    measures = read_measures(connection)
    assert measures["Confirmed deficiency rate"].numerator == 0
    assert measures["False alert rate"].rate is None


def test_false_alert_rate_leaves_out_undecided_flags(connection):
    decide(connection, "FLAG-0002-TIME-MCR", database.CONFIRMED)
    decide(connection, "FLAG-0003-SIG-MCR", database.DISMISSED)
    decide(connection, "FLAG-0004-SIG-MCR", database.MORE_INFORMATION)
    measure = read_measures(connection)["False alert rate"]
    assert (measure.numerator, measure.denominator) == (1, 2)


def test_dismissed_flag_makes_the_record_complete(connection):
    before = read_measures(connection)["Record completeness"].numerator
    decide(connection, "FLAG-0003-SIG-MCR", database.DISMISSED)
    after = read_measures(connection)["Record completeness"].numerator
    assert after == before + 1


def test_late_review_stays_in_the_denominator(connection):
    before = read_measures(connection)["Timely review rate"]
    # Due on 30 July and 8 July 2026.
    decide(
        connection, "FLAG-0002-TIME-MCR", database.CONFIRMED, date(2026, 7, 30)
    )
    decide(
        connection, "FLAG-0003-SIG-MCR", database.DISMISSED, date(2026, 7, 9)
    )
    after = read_measures(connection)["Timely review rate"]
    assert after.denominator == before.denominator
    assert after.numerator == before.numerator + 1


def test_median_days_uses_only_closed_actions(connection):
    for flag_id, days_to_close in [
        ("FLAG-0004-SIG-MCR", 4),
        ("FLAG-0005-TIME-MCR", 10),
        ("FLAG-0006-TIME-MCR", None),
    ]:
        decide(connection, flag_id, database.CONFIRMED)
        action_id = corrective_actions.assign_action(
            connection,
            flag_id,
            "Owner 1",
            "Fix the record",
            date(2026, 8, 1),
            date(2026, 8, 15),
        )
        if days_to_close:
            corrective_actions.record_correction(
                connection, action_id, "Evidence", date(2026, 8, 2)
            )
            corrective_actions.verify_correction(
                connection,
                action_id,
                "Reviewer 2",
                True,
                "Checked",
                date(2026, 8, 1 + days_to_close),
            )
    state = metrics.load_state(connection)
    assert metrics.calculate_median_closure_days(state, *WINDOW) == (7.0, 2)
    closure = read_measures(connection)["Verified closure rate"]
    assert (closure.numerator, closure.denominator) == (2, 3)


def test_scenario_e_repeats_and_matches_the_records(connection):
    flag_ids = [
        f"FLAG-{case['encounter_id'][-4:]}-TIME-MCR"
        for case in load_rows(PROJECT_ROOT / "data" / "expected_cases.csv")
        if case["case_id"] == "E"
    ]
    for flag_id in flag_ids:
        decide(
            connection,
            flag_id,
            database.CONFIRMED,
            decided_on=date(2026, 12, 1),
        )
    state = metrics.load_state(connection)
    (repeat,) = metrics.find_repeats(state).to_dict("records")
    assert (repeat["period_1"], repeat["period_2"]) == (2, 1)
    assert repeat["in_both_periods"]

    comparison = metrics.compare_periods(state).set_index("rule_id")
    row = comparison.loc["TIME-MCR"]
    assert row["rate_p1"] == pytest.approx(2 / 180 * 100)
    assert row["rate_p2"] == pytest.approx(1 / 180 * 100)
    assert row["change"] == pytest.approx(-1 / 180 * 100)


def test_one_finding_is_not_a_repeat(connection):
    decide(connection, "FLAG-0002-TIME-MCR", database.CONFIRMED)
    assert metrics.find_repeats(metrics.load_state(connection)).empty


def test_measures_match_an_independent_sql_count(example_connection):
    measures = read_measures(example_connection)
    confirmed = measures["Confirmed deficiency rate"]
    assert confirmed.numerator == count(
        example_connection,
        "SELECT COUNT(*) FROM flags WHERE current_disposition = 'Confirmed'",
    )
    assert confirmed.denominator == count(
        example_connection,
        "SELECT COUNT(DISTINCT encounter_id) FROM check_results "
        "WHERE outcome IN ('pass', 'potential_flag')",
    )
    timely = measures["Timely review rate"]
    assert timely.numerator == count(
        example_connection,
        "SELECT COUNT(*) FROM reviews WHERE due_at BETWEEN ? AND ? "
        "AND reviewed_at <= due_at",
        *WINDOW,
    )
    assert timely.denominator == count(
        example_connection,
        "SELECT COUNT(*) FROM reviews WHERE due_at BETWEEN ? AND ?",
        *WINDOW,
    )
    closure = measures["Verified closure rate"]
    assert closure.numerator == count(
        example_connection,
        "SELECT COUNT(*) FROM actions WHERE assigned_at >= ? "
        "AND due_at BETWEEN ? AND ? AND verified_at <= ?",
        WINDOW[0],
        *WINDOW,
        WINDOW[1],
    )


def test_every_comparison_has_enough_records(example_connection):
    comparison = metrics.compare_periods(metrics.load_state(example_connection))
    assert len(comparison) == 5
    assert comparison[["eligible_p1", "eligible_p2"]].min().min() >= 150


def test_summary_carries_the_data_label(example_connection):
    summary = metrics.build_summary(
        list(read_measures(example_connection).values()),
        10.5,
        96,
        "Both",
        "Synthetic demonstration data",
    )
    assert len(summary) == 6
    assert set(summary["data_label"]) == {"Synthetic demonstration data"}


def test_example_file_can_be_regenerated():
    data_directory = PROJECT_ROOT / "data"
    assert example_reviews.generate_example_reviews(
        load_config(PROJECT_ROOT / "config.json"), data_directory
    ) == load_rows(data_directory / "example_reviews.csv")


def test_examples_skip_scenarios_and_existing_decisions(connection):
    first_example = load_rows(PROJECT_ROOT / "data" / "example_reviews.csv")[0]
    decide(
        connection,
        first_example["flag_id"],
        database.DISMISSED,
        date(2026, 12, 1),
    )
    example_reviews.load_example_reviews(connection)
    assert (
        count(
            connection,
            "SELECT current_disposition FROM flags WHERE flag_id = ?",
            first_example["flag_id"],
        )
        == database.DISMISSED
    )
    for case in load_rows(PROJECT_ROOT / "data" / "expected_cases.csv"):
        assert (
            count(
                connection,
                "SELECT COUNT(*) FROM flags WHERE encounter_id = ? "
                "AND current_disposition != 'Unreviewed'",
                case["encounter_id"],
            )
            == 0
        )
    assert example_reviews.load_example_reviews(connection) == 0
