"""Demonstration app: records, rules and review queue."""

from contextlib import closing
from datetime import date, timedelta

import pandas as pd
import streamlit as st

import database

DATA_LABEL = "Synthetic demonstration data: not real clinical results."
OUTCOME_LABELS = {
    "pass": "Pass",
    "potential_flag": "Possible gap",
    "not_applicable": "Not applicable",
    "manual_review": "Manual review",
}


def read_table(connection, query, parameters=()):
    return pd.read_sql_query(query, connection, params=parameters)


def show_table(table):
    st.dataframe(table, hide_index=True, use_container_width=True)


def show_details(details):
    """Show one record as field and value pairs, with blanks made visible."""
    show_table(
        pd.DataFrame(
            {
                "Field": [name.replace("_", " ") for name in details],
                "Value": [
                    str(value) or "(blank)" for value in details.values()
                ],
            }
        )
    )


def show_records_page(connection):
    st.header("Records")
    encounters = read_table(
        connection,
        "SELECT encounters.*, COUNT(flags.flag_id) AS possible_gaps "
        "FROM encounters LEFT JOIN flags USING (encounter_id) "
        "GROUP BY encounter_id ORDER BY encounter_id",
    )
    provider_column, period_column, service_column = st.columns(3)
    filters = {
        "provider_id": provider_column.selectbox(
            "Provider", ["All", *sorted(encounters["provider_id"].unique())]
        ),
        "period_id": period_column.selectbox(
            "Period", ["All", *sorted(encounters["period_id"].unique())]
        ),
        "service_type": service_column.selectbox(
            "Service", ["All", *sorted(encounters["service_type"].unique())]
        ),
    }
    for field_name, chosen_value in filters.items():
        if chosen_value != "All":
            encounters = encounters[encounters[field_name] == chosen_value]
    if st.checkbox("Only show records with possible gaps"):
        encounters = encounters[encounters["possible_gaps"] > 0]

    st.caption(f"{len(encounters)} records")
    if encounters.empty:
        st.info("No records match these filters.")
        return
    show_table(
        encounters[
            [
                "encounter_id",
                "provider_id",
                "period_id",
                "service_type",
                "service_date",
                "possible_gaps",
            ]
        ]
    )
    encounter_id = st.selectbox("Open a record", encounters["encounter_id"])
    encounter = connection.execute(
        "SELECT * FROM encounters WHERE encounter_id = ?", (encounter_id,)
    ).fetchone()
    st.subheader(encounter_id)
    show_details(dict(encounter))

    st.subheader("Checks")
    checks = read_table(
        connection,
        "SELECT rule_id AS Rule, outcome AS Result, explanation AS Reason, "
        "fields_inspected AS 'Fields checked' FROM check_results "
        "WHERE encounter_id = ? ORDER BY rule_id",
        (encounter_id,),
    )
    checks["Result"] = checks["Result"].map(OUTCOME_LABELS)
    show_table(checks)


def show_rule(rule):
    st.markdown(f"**Looks for:** {rule['condition']}")
    st.markdown(f"**Applies to:** {rule['payer']}, {rule['service_scope']}")
    st.markdown(f"**Exceptions:** {rule['exception']}")
    st.markdown(
        f"**Source:** [{rule['document_title']}]({rule['source_url']}), "
        f"{rule['source_section']}"
    )
    st.markdown(
        f"**Version:** {rule['version']}. "
        f"**In effect from:** {rule['effective_date']}"
    )


def show_rules_page(connection):
    st.header("Rules")
    for rule in connection.execute("SELECT * FROM rules ORDER BY rule_id"):
        with st.expander(f"{rule['rule_id']}: {rule['condition']}"):
            show_rule(rule)
            st.markdown(f"**Reviewer role:** {rule['reviewer_role']}")
            st.markdown(
                "**Approval:** " + rule["approval_status"].replace("_", " ")
            )


def show_review_form(connection, flag):
    with st.form(f"review_{flag['flag_id']}"):
        reviewer = st.text_input("Reviewer name or role")
        decision = st.radio("Decision", database.DECISIONS, index=None)
        reason = st.text_area("Reason")
        service_date = date.fromisoformat(flag["created_at"])
        decided_on = st.date_input(
            "Review date (simulated)",
            value=service_date + timedelta(days=7),
            min_value=service_date,
        )
        is_submitted = st.form_submit_button("Save decision")
    if not is_submitted:
        return
    if decision is None:
        st.error("Choose a decision.")
        return
    try:
        database.record_decision(
            connection,
            flag["flag_id"],
            reviewer,
            decision,
            reason,
            decided_on,
        )
    except ValueError as error:
        st.error(str(error))
        return
    st.session_state["notice"] = f"{flag['flag_id']} saved as {decision}."
    st.rerun()


def show_review_page(connection):
    st.header("Review queue")
    st.write(
        "Each item is a possible gap. It counts as a deficiency only after "
        "a reviewer confirms it."
    )
    flags = read_table(
        connection,
        "SELECT flag_id, encounter_id, rule_id, potential_reason, due_at, "
        "current_disposition FROM flags JOIN reviews USING (flag_id) "
        "ORDER BY flag_id",
    )
    counts = flags["current_disposition"].value_counts()
    dispositions = (database.UNREVIEWED, *database.DECISIONS)
    for column, disposition in zip(st.columns(5), dispositions):
        column.metric(disposition, int(counts.get(disposition, 0)))

    chosen_disposition = st.selectbox("Show", dispositions)
    visible_flags = flags[flags["current_disposition"] == chosen_disposition]
    if visible_flags.empty:
        st.info("There are no items in this list.")
        return
    show_table(visible_flags)

    flag_id = st.selectbox("Open an item", visible_flags["flag_id"])
    flag = connection.execute(
        "SELECT * FROM flags WHERE flag_id = ?", (flag_id,)
    ).fetchone()
    encounter = connection.execute(
        "SELECT * FROM encounters WHERE encounter_id = ?",
        (flag["encounter_id"],),
    ).fetchone()
    rule = connection.execute(
        "SELECT * FROM rules WHERE rule_id = ?", (flag["rule_id"],)
    ).fetchone()

    st.subheader(flag_id)
    st.warning(f"Possible gap: {flag['potential_reason']}")
    record_column, rule_column = st.columns(2)
    with record_column:
        st.markdown("#### Record")
        show_details(dict(encounter))
    with rule_column:
        st.markdown("#### Rule")
        show_rule(rule)
        st.markdown("#### Evidence elsewhere in the record")
        st.write(encounter["other_document_note"] or "None found.")

    if flag["current_disposition"] in database.OPEN_DISPOSITIONS:
        st.markdown("#### Your decision")
        show_review_form(connection, flag)
    history = read_table(
        connection,
        "SELECT simulated_date AS 'Review date', person AS Reviewer, "
        "previous_state AS 'From', new_state AS 'To', reason AS Reason "
        "FROM audit_events WHERE item_id = ? ORDER BY event_id",
        (flag_id,),
    )
    if not history.empty:
        st.markdown("#### History")
        show_table(history)


def show_reset_control(connection):
    st.sidebar.divider()
    is_confirmed = st.sidebar.checkbox("I want to clear all decisions")
    if st.sidebar.button("Reset demonstration", disabled=not is_confirmed):
        database.reset_demonstration(connection)
        st.session_state["notice"] = "The original demonstration is restored."
        st.rerun()


PAGES = {
    "Records": show_records_page,
    "Rules": show_rules_page,
    "Review queue": show_review_page,
}


def main():
    st.set_page_config(
        page_title="Documentation Integrity Monitoring", layout="wide"
    )
    st.title("Documentation Integrity Monitoring")
    st.info(DATA_LABEL)
    notice = st.session_state.pop("notice", None)
    if notice:
        st.success(notice)
    with closing(database.connect()) as connection:
        if not database.is_ready(connection):
            database.reset_demonstration(connection)
        page_name = st.sidebar.radio("Go to", list(PAGES))
        show_reset_control(connection)
        PAGES[page_name](connection)


main()
