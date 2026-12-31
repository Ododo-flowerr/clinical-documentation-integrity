"""Checks on saved decisions, the audit trail and reset."""

import sqlite3
from contextlib import closing
from datetime import date

import pytest

import database

FLAG_ID = "FLAG-0004-SIG-MCR"
REVIEW_DATE = date(2026, 8, 1)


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


def save_decision(connection, decision, reason="Checked the record"):
    database.record_decision(
        connection, FLAG_ID, "Reviewer 1", decision, reason, REVIEW_DATE
    )


def read_disposition(connection):
    return connection.execute(
        "SELECT current_disposition FROM flags WHERE flag_id = ?", (FLAG_ID,)
    ).fetchone()[0]


def count_rows(connection, table_name):
    return connection.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[
        0
    ]


def test_new_flags_are_never_confirmed(connection):
    dispositions = connection.execute(
        "SELECT DISTINCT current_disposition FROM flags"
    ).fetchall()
    assert [row[0] for row in dispositions] == [database.UNREVIEWED]


def test_every_flag_has_a_scheduled_review(connection):
    assert count_rows(connection, "flags") == count_rows(connection, "reviews")


def test_decision_survives_a_restart(database_path):
    with closing(database.connect(database_path)) as first_connection:
        save_decision(first_connection, database.CONFIRMED)
    with closing(database.connect(database_path)) as second_connection:
        assert read_disposition(second_connection) == database.CONFIRMED


def test_more_information_can_be_decided_later(connection):
    save_decision(connection, database.MORE_INFORMATION)
    review = connection.execute(
        "SELECT reviewed_at FROM reviews WHERE flag_id = ?", (FLAG_ID,)
    ).fetchone()
    assert review["reviewed_at"] is None
    save_decision(connection, database.DISMISSED)
    events = connection.execute(
        "SELECT previous_state, new_state FROM audit_events ORDER BY event_id"
    ).fetchall()
    assert [tuple(event) for event in events] == [
        (database.UNREVIEWED, database.MORE_INFORMATION),
        (database.MORE_INFORMATION, database.DISMISSED),
    ]


def test_final_decision_cannot_be_replaced(connection):
    save_decision(connection, database.DISMISSED)
    with pytest.raises(ValueError, match="final decision"):
        save_decision(connection, database.CONFIRMED)


def test_reason_is_required(connection):
    with pytest.raises(ValueError, match="reason"):
        save_decision(connection, database.CONFIRMED, reason="  ")
    assert count_rows(connection, "audit_events") == 0


def test_review_cannot_come_before_the_service(connection):
    with pytest.raises(ValueError, match="service date"):
        database.record_decision(
            connection,
            FLAG_ID,
            "Reviewer 1",
            database.CONFIRMED,
            "Checked the record",
            date(2026, 1, 1),
        )


@pytest.mark.parametrize(
    "statement",
    ["DELETE FROM audit_events", "UPDATE audit_events SET reason = 'x'"],
)
def test_audit_events_cannot_be_changed(connection, statement):
    save_decision(connection, database.CONFIRMED)
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(statement)


def test_reset_restores_the_original_state(connection):
    save_decision(connection, database.CONFIRMED)
    database.reset_demonstration(connection)
    assert read_disposition(connection) == database.UNREVIEWED
    assert count_rows(connection, "audit_events") == 0
