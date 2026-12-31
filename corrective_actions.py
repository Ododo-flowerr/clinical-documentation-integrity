"""Manage fixes for confirmed deficiencies, from assignment to closure."""

import database

OPEN = "Open"
CORRECTED = "Corrected"
VERIFIED_CLOSED = "Verified closed"
STATUSES = (OPEN, CORRECTED, VERIFIED_CLOSED)
NO_ACTION = "No action"


def require_text(**values):
    """Return trimmed values, or explain which ones are missing."""
    trimmed = {name: value.strip() for name, value in values.items()}
    missing = [
        name.replace("_", " ") for name, value in trimmed.items() if not value
    ]
    if missing:
        raise ValueError(f"Fill in: {', '.join(missing)}.")
    return trimmed.values()


def is_same_person(first_name, second_name):
    """Compare names without being fooled by capitals or extra spaces."""
    return (
        " ".join(first_name.split()).casefold()
        == " ".join(second_name.split()).casefold()
    )


def get_action(connection, action_id, expected_status):
    action = connection.execute(
        "SELECT * FROM actions WHERE action_id = ?", (action_id,)
    ).fetchone()
    if action is None:
        raise ValueError(f"Unknown action: {action_id}")
    if action["status"] != expected_status:
        raise ValueError(f"This action must be {expected_status.lower()}.")
    return action


def assign_action(
    connection, flag_id, owner, corrective_action, assigned_on, due_on
):
    """Create an action for a confirmed deficiency and return its ID."""
    owner, corrective_action = require_text(
        owner=owner, corrective_action=corrective_action
    )
    flag = connection.execute(
        "SELECT current_disposition, reviewed_at, action_id "
        "FROM flags JOIN reviews USING (flag_id) "
        "LEFT JOIN actions ON confirmed_flag_id = flag_id "
        "WHERE flag_id = ?",
        (flag_id,),
    ).fetchone()
    if flag is None or flag["current_disposition"] != database.CONFIRMED:
        raise ValueError("Only a confirmed deficiency can have an action.")
    if flag["action_id"]:
        raise ValueError("This deficiency already has an action.")
    if assigned_on.isoformat() < flag["reviewed_at"]:
        raise ValueError("The start date cannot be before the review date.")
    if due_on < assigned_on:
        raise ValueError("The due date cannot be before the start date.")

    action_id = flag_id.replace("FLAG", "ACTION", 1)
    with connection:
        connection.execute(
            "INSERT INTO actions (action_id, confirmed_flag_id, owner, "
            "assigned_at, due_at, corrective_action, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                action_id,
                flag_id,
                owner,
                assigned_on.isoformat(),
                due_on.isoformat(),
                corrective_action,
                OPEN,
            ),
        )
        database.add_audit_event(
            connection,
            "action",
            action_id,
            owner,
            NO_ACTION,
            OPEN,
            corrective_action,
            assigned_on,
        )
    return action_id


def record_correction(connection, action_id, evidence, corrected_on):
    """Save the owner's evidence. The case stays open until verified."""
    (evidence,) = require_text(evidence=evidence)
    action = get_action(connection, action_id, OPEN)
    earliest_date = action["returned_at"] or action["assigned_at"]
    if corrected_on.isoformat() < earliest_date:
        raise ValueError(f"The fix date cannot be before {earliest_date}.")
    with connection:
        connection.execute(
            "UPDATE actions SET status = ?, corrected_at = ?, "
            "closure_evidence = ? WHERE action_id = ?",
            (CORRECTED, corrected_on.isoformat(), evidence, action_id),
        )
        database.add_audit_event(
            connection,
            "action",
            action_id,
            action["owner"],
            OPEN,
            CORRECTED,
            evidence,
            corrected_on,
        )


def verify_correction(
    connection, action_id, verifier, is_accepted, reason, verified_on
):
    """Close a fix, or send it back. The owner cannot verify their own."""
    verifier, reason = require_text(verifier=verifier, reason=reason)
    action = get_action(connection, action_id, CORRECTED)
    if is_same_person(verifier, action["owner"]):
        raise ValueError("Someone other than the owner must check the fix.")
    if verified_on.isoformat() < action["corrected_at"]:
        raise ValueError("The check date cannot be before the fix date.")
    new_status = VERIFIED_CLOSED if is_accepted else OPEN
    date_field = "verified_at" if is_accepted else "returned_at"
    with connection:
        connection.execute(
            f"UPDATE actions SET status = ?, verifier = ?, {date_field} = ? "
            "WHERE action_id = ?",
            (new_status, verifier, verified_on.isoformat(), action_id),
        )
        database.add_audit_event(
            connection,
            "action",
            action_id,
            verifier,
            CORRECTED,
            new_status,
            reason,
            verified_on,
        )
