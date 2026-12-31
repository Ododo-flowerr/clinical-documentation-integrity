"""Checks on assigning, correcting and closing a deficiency."""

from contextlib import closing
from datetime import date

import pytest

import corrective_actions
import database

FLAG_ID = "FLAG-0004-SIG-MCR"
ACTION_ID = "ACTION-0004-SIG-MCR"


@pytest.fixture
def connection(tmp_path):
    with closing(database.connect(tmp_path / "test.db")) as open_connection:
        database.reset_demonstration(open_connection)
        yield open_connection


def decide(connection, decision):
    database.record_decision(
        connection,
        FLAG_ID,
        "Reviewer 1",
        decision,
        "Checked the record",
        date(2026, 8, 1),
    )


def assign(connection, assigned_on=date(2026, 8, 2), due_on=date(2026, 8, 16)):
    return corrective_actions.assign_action(
        connection,
        FLAG_ID,
        "Owner 1",
        "Ask the author for an attestation",
        assigned_on,
        due_on,
    )


def correct(connection, corrected_on=date(2026, 8, 10)):
    corrective_actions.record_correction(
        connection, ACTION_ID, "Attestation filed", corrected_on
    )


def verify(
    connection,
    verifier="Reviewer 2",
    is_accepted=True,
    verified_on=date(2026, 8, 12),
):
    corrective_actions.verify_correction(
        connection,
        ACTION_ID,
        verifier,
        is_accepted,
        "Checked the attestation",
        verified_on,
    )


def read_action(connection):
    return connection.execute(
        "SELECT * FROM actions WHERE action_id = ?", (ACTION_ID,)
    ).fetchone()


@pytest.mark.parametrize(
    "decision",
    [None, database.DISMISSED, database.MORE_INFORMATION],
)
def test_only_confirmed_deficiencies_get_an_action(connection, decision):
    if decision:
        decide(connection, decision)
    with pytest.raises(ValueError, match="confirmed deficiency"):
        assign(connection)


def test_a_deficiency_gets_only_one_action(connection):
    decide(connection, database.CONFIRMED)
    assign(connection)
    with pytest.raises(ValueError, match="already has an action"):
        assign(connection)


@pytest.mark.parametrize(
    ("assigned_on", "due_on"),
    [
        (date(2026, 7, 31), date(2026, 8, 16)),
        (date(2026, 8, 2), date(2026, 8, 1)),
    ],
)
def test_action_dates_must_be_in_order(connection, assigned_on, due_on):
    decide(connection, database.CONFIRMED)
    with pytest.raises(ValueError, match="cannot be before"):
        assign(connection, assigned_on, due_on)


def test_action_cannot_close_before_the_fix_is_recorded(connection):
    decide(connection, database.CONFIRMED)
    assign(connection)
    with pytest.raises(ValueError, match="must be corrected"):
        verify(connection)


@pytest.mark.parametrize("verifier", ["Owner 1", " owner  1 "])
def test_owner_cannot_verify_their_own_fix(connection, verifier):
    decide(connection, database.CONFIRMED)
    assign(connection)
    correct(connection)
    with pytest.raises(ValueError, match="other than the owner"):
        verify(connection, verifier=verifier)
    assert read_action(connection)["status"] == corrective_actions.CORRECTED


def test_closed_action_keeps_its_evidence_and_history(connection):
    decide(connection, database.CONFIRMED)
    assign(connection)
    correct(connection)
    verify(connection)
    action = read_action(connection)
    assert action["status"] == corrective_actions.VERIFIED_CLOSED
    assert action["closure_evidence"] == "Attestation filed"
    assert action["verified_at"] == "2026-08-12"
    new_states = connection.execute(
        "SELECT new_state FROM audit_events ORDER BY event_id"
    ).fetchall()
    assert [row[0] for row in new_states] == [
        database.CONFIRMED,
        corrective_actions.OPEN,
        corrective_actions.CORRECTED,
        corrective_actions.VERIFIED_CLOSED,
    ]


def test_original_record_does_not_change(connection):
    query = "SELECT * FROM encounters WHERE encounter_id = 'ENC-0004'"
    original = tuple(connection.execute(query).fetchone())
    decide(connection, database.CONFIRMED)
    assign(connection)
    correct(connection)
    verify(connection)
    assert tuple(connection.execute(query).fetchone()) == original


def test_a_returned_fix_can_be_corrected_again(connection):
    decide(connection, database.CONFIRMED)
    assign(connection)
    correct(connection)
    verify(connection, is_accepted=False)
    assert read_action(connection)["status"] == corrective_actions.OPEN
    with pytest.raises(ValueError, match="cannot be before"):
        correct(connection, date(2026, 8, 11))
    correct(connection, date(2026, 8, 13))
    verify(connection, verified_on=date(2026, 8, 14))
    assert (
        read_action(connection)["status"] == corrective_actions.VERIFIED_CLOSED
    )


def test_reset_clears_actions(connection):
    decide(connection, database.CONFIRMED)
    assign(connection)
    database.reset_demonstration(connection)
    assert read_action(connection) is None


def test_older_database_gains_actions_and_keeps_decisions(connection):
    decide(connection, database.CONFIRMED)
    connection.execute("DROP TABLE actions")
    database.prepare(connection)
    assert assign(connection) == ACTION_ID
