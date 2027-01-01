"""Create and load example reviewer activity for the dashboard.

The reviewers and results are invented. The activity is built from the
constructed truth, so it is a test fixture and not evidence that the checks
are accurate. Scenario records are left out, so a person can walk through
them in the app.
"""

import random
from datetime import date, timedelta
from pathlib import Path

import corrective_actions
import database
from generate_data import PROJECT_ROOT, load_config, write_csv
from rules_engine import POTENTIAL_FLAG, evaluate_encounters, load_rows

EXAMPLE_FILE_NAME = "example_reviews.csv"
REVIEWER = "Example reviewer"
OWNERS = ("Example clinician 1", "Example clinician 2")
VERIFIER = "Example verifier"
ACTION_DAYS = 14

EXAMPLE_FIELDS = [
    "flag_id",
    "reviewer",
    "decision",
    "reason",
    "decided_on",
    "owner",
    "corrective_action",
    "assigned_on",
    "due_on",
    "evidence",
    "corrected_on",
    "verifier",
    "verified_on",
]
DECISION_REASONS = {
    database.CONFIRMED: "The information is not in the record.",
    database.DISMISSED: "The evidence is elsewhere in the record.",
    database.MORE_INFORMATION: "Waiting for a reply from the clinician.",
}
CORRECTIONS = {
    "session_time": "Ask the clinician to add a dated late entry for the time.",
    "signature": "Ask the author to resolve the missing signature.",
    "assessment": "Locate or complete the Comprehensive Assessment.",
}


def build_example_row(generator, flag_id, true_state, family, service_date):
    """Build one example review, plus a fix when the gap is confirmed."""
    row = dict.fromkeys(EXAMPLE_FIELDS, "")
    review_draw = generator.random()
    if review_draw < 0.08:
        return None
    if review_draw < 0.13:
        decision = database.MORE_INFORMATION
    elif true_state == "false_alert":
        decision = database.DISMISSED
    else:
        decision = database.CONFIRMED
    # Some reviews finish after the 14-day window, so timeliness can vary.
    decided_on = service_date + timedelta(days=generator.randint(2, 17))
    row.update(
        flag_id=flag_id,
        reviewer=REVIEWER,
        decision=decision,
        reason=DECISION_REASONS[decision],
        decided_on=decided_on.isoformat(),
    )
    if decision != database.CONFIRMED or generator.random() < 0.1:
        return row

    assigned_on = decided_on + timedelta(days=generator.randint(0, 2))
    row.update(
        owner=generator.choice(OWNERS),
        corrective_action=CORRECTIONS[family],
        assigned_on=assigned_on.isoformat(),
        due_on=(assigned_on + timedelta(days=ACTION_DAYS)).isoformat(),
    )
    if generator.random() < 0.15:
        return row
    corrected_on = assigned_on + timedelta(days=generator.randint(2, 14))
    row.update(
        evidence="Example evidence of the correction.",
        corrected_on=corrected_on.isoformat(),
    )
    if generator.random() < 0.1:
        return row
    verified_on = corrected_on + timedelta(days=generator.randint(1, 5))
    row.update(verifier=VERIFIER, verified_on=verified_on.isoformat())
    return row


def generate_example_reviews(config, data_directory):
    """Return the same example activity every time for the same data."""
    data_directory = Path(data_directory)
    encounters = load_rows(data_directory / "encounters.csv")
    rules = load_rows(data_directory / "rules.csv")
    families = {rule["rule_id"]: rule["check_family"] for rule in rules}
    service_dates = {
        encounter["encounter_id"]: date.fromisoformat(encounter["service_date"])
        for encounter in encounters
    }
    true_states = {
        (truth_row["encounter_id"], truth_row["check_family"]): truth_row[
            "true_state"
        ]
        for truth_row in load_rows(data_directory / "synthetic_truth.csv")
    }
    scenario_ids = {
        case["encounter_id"]
        for case in load_rows(data_directory / "expected_cases.csv")
    }
    generator = random.Random(config["random_seed"])
    rows = []
    for result in evaluate_encounters(encounters, rules):
        if (
            result.outcome != POTENTIAL_FLAG
            or result.encounter_id in scenario_ids
        ):
            continue
        family = families[result.rule_id]
        row = build_example_row(
            generator,
            result.flag_id,
            true_states[result.encounter_id, family],
            family,
            service_dates[result.encounter_id],
        )
        if row:
            rows.append(row)
    return rows


def load_example_reviews(connection, data_directory=database.DATA_DIRECTORY):
    """Apply examples to unreviewed flags and return how many were added.

    Everything goes through the same checks and audit trail as a decision
    made in the app. Flags that a person has already reviewed are skipped.
    """
    unreviewed = {
        row["flag_id"]
        for row in connection.execute(
            "SELECT flag_id FROM flags WHERE current_disposition = ?",
            (database.UNREVIEWED,),
        )
    }
    added_count = 0
    for row in load_rows(Path(data_directory) / EXAMPLE_FILE_NAME):
        if row["flag_id"] not in unreviewed:
            continue
        added_count += 1
        database.record_decision(
            connection,
            row["flag_id"],
            row["reviewer"],
            row["decision"],
            row["reason"],
            date.fromisoformat(row["decided_on"]),
        )
        if not row["owner"]:
            continue
        action_id = corrective_actions.assign_action(
            connection,
            row["flag_id"],
            row["owner"],
            row["corrective_action"],
            date.fromisoformat(row["assigned_on"]),
            date.fromisoformat(row["due_on"]),
        )
        if not row["corrected_on"]:
            continue
        corrective_actions.record_correction(
            connection,
            action_id,
            row["evidence"],
            date.fromisoformat(row["corrected_on"]),
        )
        if row["verified_on"]:
            corrective_actions.verify_correction(
                connection,
                action_id,
                row["verifier"],
                True,
                "Example check of the correction.",
                date.fromisoformat(row["verified_on"]),
            )
    return added_count


def main():
    data_directory = PROJECT_ROOT / "data"
    rows = generate_example_reviews(
        load_config(PROJECT_ROOT / "config.json"), data_directory
    )
    write_csv(data_directory / EXAMPLE_FILE_NAME, EXAMPLE_FIELDS, rows)
    print(f"Generated {len(rows)} example reviews.")


if __name__ == "__main__":
    main()
