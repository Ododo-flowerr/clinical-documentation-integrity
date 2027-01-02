"""Replay scenarios A to G from a reset dataset."""

from contextlib import closing
from datetime import date, timedelta

import pytest

import corrective_actions
import database
import metrics
from generate_data import PROJECT_ROOT
from rules_engine import load_rows


@pytest.fixture
def database_path(tmp_path):
    path = tmp_path / "test.db"
    with closing(database.connect(path)) as connection:
        database.reset_demonstration(connection)
    return path


@pytest.fixture
def connection(database_path):
    with closing(database.connect(database_path)) as open_connection:
        yield open_connection


def read_case_flags(connection, case_id):
    """Return the flags raised on the records of one scenario."""
    encounter_ids = [
        case["encounter_id"]
        for case in load_rows(PROJECT_ROOT / "data" / "expected_cases.csv")
        if case["case_id"] == case_id
    ]
    assert encounter_ids
    placeholders = ", ".join("?" for _ in encounter_ids)
    return connection.execute(
        "SELECT * FROM flags JOIN reviews USING (flag_id) "
        f"WHERE encounter_id IN ({placeholders}) ORDER BY flag_id",
        encounter_ids,
    ).fetchall()


def decide(connection, flag, decision, days_after_due=0):
    decided_on = date.fromisoformat(flag["due_at"]) + timedelta(
        days=days_after_due
    )
    database.record_decision(
        connection,
        flag["flag_id"],
        "Reviewer 1",
        decision,
        "Checked",
        decided_on,
    )
    return decided_on


def count_confirmed(connection):
    return connection.execute(
        "SELECT COUNT(*) FROM flags WHERE current_disposition = ?",
        (database.CONFIRMED,),
    ).fetchone()[0]


def test_a_complete_record_has_no_flag(connection):
    assert read_case_flags(connection, "A") == []


def test_b_missing_time_links_to_a_versioned_rule(connection):
    (flag,) = read_case_flags(connection, "B")
    rule = connection.execute(
        "SELECT * FROM rules WHERE rule_id = ?", (flag["rule_id"],)
    ).fetchone()
    assert rule["source_url"] and rule["version"] and rule["effective_date"]
    assert flag["current_disposition"] == database.UNREVIEWED


def test_c_dismissed_flag_is_not_a_deficiency(connection):
    (flag,) = read_case_flags(connection, "C")
    decide(connection, flag, database.DISMISSED)
    assert count_confirmed(connection) == 0
    event = connection.execute("SELECT * FROM audit_events").fetchone()
    assert (event["item_id"], event["new_state"], event["reason"]) == (
        flag["flag_id"],
        database.DISMISSED,
        "Checked",
    )


def test_d_correction_is_verified_before_closure(connection):
    (flag,) = read_case_flags(connection, "D")
    decided_on = decide(connection, flag, database.CONFIRMED)
    action_id = corrective_actions.assign_action(
        connection,
        flag["flag_id"],
        "Owner 1",
        "Ask the author for an attestation",
        decided_on,
        decided_on + timedelta(days=14),
    )
    corrective_actions.record_correction(
        connection, action_id, "Attestation filed", decided_on
    )
    corrective_actions.verify_correction(
        connection, action_id, "Reviewer 2", True, "Checked", decided_on
    )
    action = connection.execute("SELECT * FROM actions").fetchone()
    assert action["status"] == corrective_actions.VERIFIED_CLOSED
    assert action["closure_evidence"] == "Attestation filed"
    assert count_confirmed(connection) == 1


def test_e_repeats_appear_in_both_periods(connection):
    for flag in read_case_flags(connection, "E"):
        decide(connection, flag, database.CONFIRMED)
    (repeat,) = metrics.find_repeats(metrics.load_state(connection)).to_dict(
        "records"
    )
    assert repeat["total"] == 3
    assert repeat["in_both_periods"]


def test_f_overdue_review_stays_in_the_timely_rate(connection):
    (late_flag,) = read_case_flags(connection, "B")
    (timely_flag,) = read_case_flags(connection, "C")
    decide(connection, late_flag, database.CONFIRMED, days_after_due=1)
    decide(connection, timely_flag, database.DISMISSED)
    timely_rate, _ = metrics.calculate_timeliness_measures(
        metrics.load_state(connection), "2026-05-01", "2026-10-31"
    )
    due_count = connection.execute(
        "SELECT COUNT(*) FROM reviews "
        "WHERE due_at BETWEEN '2026-05-01' AND '2026-10-31'"
    ).fetchone()[0]
    assert (timely_rate.numerator, timely_rate.denominator) == (1, due_count)


def test_g_decisions_survive_a_restart_until_reset(database_path):
    with closing(database.connect(database_path)) as connection:
        (flag,) = read_case_flags(connection, "B")
        decide(connection, flag, database.CONFIRMED)
    with closing(database.connect(database_path)) as connection:
        assert count_confirmed(connection) == 1
        database.reset_demonstration(connection)
        assert count_confirmed(connection) == 0
