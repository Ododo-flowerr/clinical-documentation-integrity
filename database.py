"""Store the demonstration state so decisions survive a restart."""

import csv
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from rules_engine import POTENTIAL_FLAG, evaluate_encounters

PROJECT_ROOT = Path(__file__).resolve().parent
DATA_DIRECTORY = PROJECT_ROOT / "data"
DATABASE_PATH = PROJECT_ROOT / "demonstration.db"

REVIEW_WINDOW_DAYS = 14

UNREVIEWED = "Unreviewed"
CONFIRMED = "Confirmed"
DISMISSED = "Dismissed"
MORE_INFORMATION = "More information needed"
NOT_APPLICABLE = "Not applicable"
DECISIONS = (CONFIRMED, DISMISSED, MORE_INFORMATION, NOT_APPLICABLE)
OPEN_DISPOSITIONS = (UNREVIEWED, MORE_INFORMATION)

STATE_TABLES = (
    "audit_events",
    "actions",
    "reviews",
    "flags",
    "check_results",
)
SOURCE_TABLES = ("rules", "encounters")

STATE_SCHEMA = """
CREATE TABLE check_results (
    encounter_id TEXT NOT NULL REFERENCES encounters (encounter_id),
    rule_id TEXT NOT NULL REFERENCES rules (rule_id),
    rule_version TEXT NOT NULL,
    outcome TEXT NOT NULL,
    fields_inspected TEXT NOT NULL,
    explanation TEXT NOT NULL,
    PRIMARY KEY (encounter_id, rule_id)
);
CREATE TABLE flags (
    flag_id TEXT PRIMARY KEY,
    encounter_id TEXT NOT NULL REFERENCES encounters (encounter_id),
    rule_id TEXT NOT NULL REFERENCES rules (rule_id),
    potential_reason TEXT NOT NULL,
    created_at TEXT NOT NULL,
    current_disposition TEXT NOT NULL,
    reviewer_comment TEXT NOT NULL DEFAULT ''
);
CREATE TABLE reviews (
    review_id TEXT PRIMARY KEY,
    flag_id TEXT NOT NULL UNIQUE REFERENCES flags (flag_id),
    assigned_reviewer TEXT NOT NULL DEFAULT '',
    due_at TEXT NOT NULL,
    reviewed_at TEXT,
    decision TEXT,
    supporting_reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at TEXT NOT NULL,
    simulated_date TEXT NOT NULL,
    person TEXT NOT NULL,
    item_type TEXT NOT NULL,
    item_id TEXT NOT NULL,
    previous_state TEXT NOT NULL,
    new_state TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE TRIGGER audit_events_block_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'Audit events cannot be changed'); END;
CREATE TRIGGER audit_events_block_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'Audit events cannot be deleted'); END;
"""

ACTIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    action_id TEXT PRIMARY KEY,
    confirmed_flag_id TEXT NOT NULL UNIQUE REFERENCES flags (flag_id),
    owner TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    corrective_action TEXT NOT NULL,
    corrected_at TEXT,
    closure_evidence TEXT NOT NULL DEFAULT '',
    returned_at TEXT,
    verifier TEXT NOT NULL DEFAULT '',
    verified_at TEXT,
    status TEXT NOT NULL
)
"""


def connect(database_path=DATABASE_PATH):
    connection = sqlite3.connect(database_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def load_source_table(connection, table_name, key_field, data_directory):
    """Copy one source CSV into its own table without changing any value."""
    file_path = Path(data_directory) / f"{table_name}.csv"
    with open(file_path, newline="", encoding="utf-8") as csv_file:
        reader = csv.DictReader(csv_file)
        field_names = reader.fieldnames
        rows = list(reader)
    columns = ", ".join(
        f"{field_name} TEXT NOT NULL"
        + (" PRIMARY KEY" if field_name == key_field else "")
        for field_name in field_names
    )
    placeholders = ", ".join(f":{field_name}" for field_name in field_names)
    connection.execute(f"CREATE TABLE {table_name} ({columns})")
    connection.executemany(
        f"INSERT INTO {table_name} VALUES ({placeholders})", rows
    )
    return rows


def reset_demonstration(connection, data_directory=DATA_DIRECTORY):
    """Rebuild every table from the seeded files and clear all decisions."""
    for table_name in STATE_TABLES + SOURCE_TABLES:
        connection.execute(f"DROP TABLE IF EXISTS {table_name}")
    encounters = load_source_table(
        connection, "encounters", "encounter_id", data_directory
    )
    rules = load_source_table(connection, "rules", "rule_id", data_directory)
    connection.executescript(STATE_SCHEMA)
    connection.execute(ACTIONS_SCHEMA)
    service_dates = {
        encounter["encounter_id"]: date.fromisoformat(encounter["service_date"])
        for encounter in encounters
    }
    for result in evaluate_encounters(encounters, rules):
        connection.execute(
            "INSERT INTO check_results VALUES (?, ?, ?, ?, ?, ?)",
            (
                result.encounter_id,
                result.rule_id,
                result.rule_version,
                result.outcome,
                ", ".join(result.fields_inspected),
                result.explanation,
            ),
        )
        if result.outcome != POTENTIAL_FLAG:
            continue
        service_date = service_dates[result.encounter_id]
        due_date = service_date + timedelta(days=REVIEW_WINDOW_DAYS)
        connection.execute(
            "INSERT INTO flags VALUES (?, ?, ?, ?, ?, ?, '')",
            (
                result.flag_id,
                result.encounter_id,
                result.rule_id,
                result.explanation,
                service_date.isoformat(),
                UNREVIEWED,
            ),
        )
        connection.execute(
            "INSERT INTO reviews (review_id, flag_id, due_at) VALUES (?, ?, ?)",
            (
                result.flag_id.replace("FLAG", "REVIEW", 1),
                result.flag_id,
                due_date.isoformat(),
            ),
        )
    connection.commit()


def is_ready(connection):
    row = connection.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE name = 'audit_events'"
    ).fetchone()
    return row[0] == 1


def prepare(connection):
    """Build the database on first use, or add tables from a newer version."""
    if is_ready(connection):
        connection.execute(ACTIONS_SCHEMA)
        connection.commit()
    else:
        reset_demonstration(connection)


def add_audit_event(
    connection,
    item_type,
    item_id,
    person,
    previous_state,
    new_state,
    reason,
    simulated_date,
):
    """Append one event. The caller commits it with the matching change."""
    connection.execute(
        "INSERT INTO audit_events (recorded_at, simulated_date, person, "
        "item_type, item_id, previous_state, new_state, reason) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            simulated_date.isoformat(),
            person,
            item_type,
            item_id,
            previous_state,
            new_state,
            reason,
        ),
    )


def record_decision(
    connection, flag_id, reviewer, decision, reason, decided_on
):
    """Save a reviewer decision and its audit event together."""
    reviewer, reason = reviewer.strip(), reason.strip()
    if decision not in DECISIONS:
        raise ValueError(f"Unknown decision: {decision}")
    if not reviewer or not reason:
        raise ValueError("Enter both a reviewer and a reason.")
    flag = connection.execute(
        "SELECT * FROM flags WHERE flag_id = ?", (flag_id,)
    ).fetchone()
    if flag is None:
        raise ValueError(f"Unknown flag: {flag_id}")
    previous_state = flag["current_disposition"]
    if previous_state not in OPEN_DISPOSITIONS:
        raise ValueError("This flag already has a final decision.")
    if decided_on.isoformat() < flag["created_at"]:
        raise ValueError("The review date cannot be before the service date.")
    with connection:
        connection.execute(
            "UPDATE flags SET current_disposition = ?, reviewer_comment = ? "
            "WHERE flag_id = ?",
            (decision, reason, flag_id),
        )
        # A request for more information leaves the review open, so it is
        # not counted as completed.
        completed_on = (
            None if decision == MORE_INFORMATION else decided_on.isoformat()
        )
        connection.execute(
            "UPDATE reviews SET assigned_reviewer = ?, reviewed_at = ?, "
            "decision = ?, supporting_reason = ? WHERE flag_id = ?",
            (reviewer, completed_on, decision, reason, flag_id),
        )
        add_audit_event(
            connection,
            "flag",
            flag_id,
            reviewer,
            previous_state,
            decision,
            reason,
            decided_on,
        )
