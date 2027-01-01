"""Demonstration app for the documentation integrity workflow."""

from contextlib import closing
from datetime import date, timedelta

import altair
import pandas as pd
import streamlit as st

import corrective_actions
import database
import example_reviews
import metrics
from generate_data import PROJECT_ROOT, load_config

DATA_LABEL = "Synthetic demonstration data: not real clinical results."
OUTCOME_LABELS = {
    "pass": "Pass",
    "potential_flag": "Possible gap",
    "not_applicable": "Not applicable",
    "manual_review": "Manual review",
}
PERIOD_COLORS = {"Period 1": "#257de0", "Period 2": "#f47230"}
CONSTRUCTED_NOTE = (
    "The lower Period 2 rates were built into the fictional data. They do "
    "not show a real improvement."
)


def read_table(connection, query, parameters=()):
    return pd.read_sql_query(query, connection, params=parameters)


def show_table(table):
    st.dataframe(table, hide_index=True, width="stretch")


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


def save_change(success_message, change, *arguments):
    """Run a change, then refresh. Show the reason if it is not allowed."""
    try:
        change(*arguments)
    except ValueError as error:
        st.error(str(error))
        return
    st.session_state["notice"] = success_message
    st.rerun()


def show_history(connection, *item_ids):
    placeholders = ", ".join("?" for _ in item_ids)
    history = read_table(
        connection,
        "SELECT simulated_date AS Date, person AS Person, "
        "previous_state AS 'From', new_state AS 'To', reason AS Reason "
        f"FROM audit_events WHERE item_id IN ({placeholders}) "
        "ORDER BY event_id",
        item_ids,
    )
    if not history.empty:
        st.markdown("#### History")
        show_table(history)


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
    save_change(
        f"{flag['flag_id']} saved as {decision}.",
        database.record_decision,
        connection,
        flag["flag_id"],
        reviewer,
        decision,
        reason,
        decided_on,
    )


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
    show_history(connection, flag_id)


def show_assignment_form(connection):
    waiting = read_table(
        connection,
        "SELECT flag_id, encounter_id, potential_reason, reviewed_at "
        "FROM flags JOIN reviews USING (flag_id) "
        "LEFT JOIN actions ON confirmed_flag_id = flag_id "
        "WHERE current_disposition = ? AND action_id IS NULL "
        "ORDER BY flag_id",
        (database.CONFIRMED,),
    )
    st.subheader("Confirmed, waiting for an action")
    if waiting.empty:
        st.info("Nothing is waiting. Confirm an item in the review queue.")
        return
    show_table(waiting)
    flag_id = st.selectbox("Assign an action for", waiting["flag_id"])
    reviewed_at = waiting.set_index("flag_id").loc[flag_id, "reviewed_at"]
    review_date = date.fromisoformat(reviewed_at)
    with st.form(f"assign_{flag_id}"):
        owner = st.text_input("Person responsible")
        corrective_action = st.text_area("What needs to be done")
        assigned_on = st.date_input(
            "Start date (simulated)", value=review_date, min_value=review_date
        )
        due_on = st.date_input(
            "Due date (simulated)",
            value=review_date + timedelta(days=14),
            min_value=review_date,
        )
        is_submitted = st.form_submit_button("Assign action")
    if is_submitted:
        save_change(
            f"Action assigned for {flag_id}.",
            corrective_actions.assign_action,
            connection,
            flag_id,
            owner,
            corrective_action,
            assigned_on,
            due_on,
        )


def show_correction_form(connection, action):
    earliest_date = date.fromisoformat(
        action["returned_at"] or action["assigned_at"]
    )
    with st.form(f"correct_{action['action_id']}"):
        evidence = st.text_area("Evidence that the fix was made")
        corrected_on = st.date_input(
            "Fix date (simulated)",
            value=earliest_date,
            min_value=earliest_date,
        )
        is_submitted = st.form_submit_button("Record the fix")
    if is_submitted:
        save_change(
            f"Fix recorded for {action['action_id']}. It needs a check.",
            corrective_actions.record_correction,
            connection,
            action["action_id"],
            evidence,
            corrected_on,
        )


def show_verification_form(connection, action):
    corrected_date = date.fromisoformat(action["corrected_at"])
    accept_label, return_label = "Close the case", "Send it back"
    with st.form(f"verify_{action['action_id']}"):
        verifier = st.text_input(
            "Checked by", help=f"Cannot be the owner, {action['owner']}."
        )
        result = st.radio("Result", [accept_label, return_label], index=None)
        reason = st.text_area("Reason")
        verified_on = st.date_input(
            "Check date (simulated)",
            value=corrected_date,
            min_value=corrected_date,
        )
        is_submitted = st.form_submit_button("Save check")
    if not is_submitted:
        return
    if result is None:
        st.error("Choose a result.")
        return
    save_change(
        f"Check saved for {action['action_id']}.",
        corrective_actions.verify_correction,
        connection,
        action["action_id"],
        verifier,
        result == accept_label,
        reason,
        verified_on,
    )


def show_actions_page(connection):
    st.header("Corrective actions")
    st.write(
        "A case closes only after someone other than the owner checks the fix."
    )
    actions = read_table(
        connection,
        "SELECT action_id, owner, corrective_action, assigned_at, due_at, "
        "status FROM actions ORDER BY action_id",
    )
    counts = actions["status"].value_counts()
    for column, status in zip(st.columns(3), corrective_actions.STATUSES):
        column.metric(status, int(counts.get(status, 0)))
    show_assignment_form(connection)

    st.subheader("Actions")
    if actions.empty:
        st.info("No actions yet.")
        return
    show_table(actions)
    action_id = st.selectbox("Open an action", actions["action_id"])
    action = connection.execute(
        "SELECT * FROM actions WHERE action_id = ?", (action_id,)
    ).fetchone()
    st.subheader(action_id)
    show_details({name: action[name] or "" for name in action.keys()})
    if action["status"] == corrective_actions.OPEN:
        show_correction_form(connection, action)
    elif action["status"] == corrective_actions.CORRECTED:
        show_verification_form(connection, action)
    show_history(connection, action["confirmed_flag_id"], action_id)


def choose_provider(connection):
    providers = [
        row["provider_id"]
        for row in connection.execute(
            "SELECT DISTINCT provider_id FROM encounters ORDER BY provider_id"
        )
    ]
    choice = st.selectbox("Provider", ["Both", *providers])
    return None if choice == "Both" else choice


def show_repeats_page(connection):
    st.header("Repeat problems")
    st.write(
        "A problem repeats when the same rule has two or more confirmed "
        "findings for the same provider and service."
    )
    state = metrics.load_state(connection, choose_provider(connection))
    repeats = metrics.find_repeats(state)
    if repeats.empty:
        st.info("No repeats yet. Confirm items in the review queue first.")
        return
    repeats["in_both_periods"] = repeats["in_both_periods"].map(
        {True: "Yes", False: "No"}
    )
    show_table(
        repeats.rename(columns=lambda name: name.replace("_", " ").capitalize())
    )
    st.caption(f"Counts are confirmed findings. {DATA_LABEL}")


def format_measure(measure):
    if measure.rate is None:
        return "No data"
    if measure.name == "Confirmed deficiency rate":
        return f"{measure.rate:.1f} per 100"
    return f"{measure.rate:.1f}%"


def show_measures(measures, median_days, closed_count):
    columns = [*st.columns(3), *st.columns(3)]
    for column, measure in zip(columns, measures):
        column.metric(
            measure.name, format_measure(measure), help=measure.definition
        )
        column.caption(f"{measure.numerator} of {measure.denominator}")
    columns[-1].metric(
        "Median time to verified closure",
        "No data" if median_days is None else f"{median_days:g} days",
        help="From assignment to verified closure, closed actions only.",
    )
    columns[-1].caption(f"{closed_count} closed actions")


def show_comparison_chart(comparison):
    """Draw both periods side by side for each rule."""
    chart_data = pd.concat(
        [
            pd.DataFrame(
                {
                    "Rule": comparison["rule_id"],
                    "Period": f"Period {number}",
                    "Rate": comparison[f"rate_p{number}"].round(1),
                    "Confirmed": comparison[f"confirmed_p{number}"],
                    "Eligible": comparison[f"eligible_p{number}"],
                }
            )
            for number in (1, 2)
        ]
    )
    base = altair.Chart(chart_data).encode(
        x=altair.X(
            "Rule:N",
            title=None,
            axis=altair.Axis(labelAngle=0),
            scale=altair.Scale(paddingInner=0.5, paddingOuter=0.25),
        ),
        xOffset=altair.XOffset(
            "Period:N", scale=altair.Scale(paddingInner=0.1)
        ),
        y=altair.Y("Rate:Q", title="Confirmed per 100 eligible records"),
        tooltip=[
            "Rule",
            "Period",
            altair.Tooltip("Rate:Q", format=".1f"),
            "Confirmed",
            "Eligible",
        ],
    )
    bars = base.mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
        color=altair.Color(
            "Period:N",
            scale=altair.Scale(
                domain=list(PERIOD_COLORS), range=list(PERIOD_COLORS.values())
            ),
            legend=altair.Legend(orient="top", title=None),
        )
    )
    labels = base.mark_text(dy=-8, color="gray").encode(
        text=altair.Text("Rate:Q", format=".1f")
    )
    st.altair_chart(
        (bars + labels).properties(height=320, title=DATA_LABEL),
        width="stretch",
    )


def show_comparison(state):
    st.subheader("Before and after, by rule")
    comparison = metrics.compare_periods(state)
    if comparison[["confirmed_p1", "confirmed_p2"]].to_numpy().sum() == 0:
        st.info("There are no confirmed findings to compare yet.")
        return comparison
    show_comparison_chart(comparison)
    st.caption(
        f"{CONSTRUCTED_NOTE} Only rule and service groups with at least "
        f"{metrics.MINIMUM_COMPARABLE_RECORDS} eligible records in each "
        "period are compared. Undecided flags are not counted."
    )
    show_table(
        pd.DataFrame(
            {
                "Rule": comparison["rule_id"],
                "Provider": comparison["provider_id"],
                "Service": comparison["service_type"],
                "Period 1": comparison["confirmed_p1"].astype(str)
                + " of "
                + comparison["eligible_p1"].astype(str),
                "Period 1 rate": comparison["rate_p1"].round(1),
                "Period 2": comparison["confirmed_p2"].astype(str)
                + " of "
                + comparison["eligible_p2"].astype(str),
                "Period 2 rate": comparison["rate_p2"].round(1),
                "Change": comparison["change"].round(1),
            }
        )
    )
    return comparison


def show_dashboard_page(connection):
    st.header("Dashboard")
    provider_column, period_column = st.columns(2)
    with provider_column:
        provider_id = choose_provider(connection)
    periods = load_config(PROJECT_ROOT / "config.json")["periods"]
    period_choice = period_column.selectbox("Period", ["Both", *periods])
    period_ids = list(periods) if period_choice == "Both" else [period_choice]
    start_date = periods[period_ids[0]]["start"]
    end_date = periods[period_ids[-1]]["end"]

    state = metrics.load_state(connection, provider_id)
    flags = state.flags[state.flags["period_id"].isin(period_ids)]
    counts = flags["current_disposition"].value_counts()
    count_columns = st.columns(4)
    count_columns[0].metric("Possible gaps", len(flags))
    for column, dispositions in zip(
        count_columns[1:],
        [
            (database.CONFIRMED,),
            metrics.CLEARED_DISPOSITIONS,
            database.OPEN_DISPOSITIONS,
        ],
    ):
        column.metric(
            {
                database.CONFIRMED: "Confirmed",
                database.DISMISSED: "Cleared",
                database.UNREVIEWED: "Waiting for a decision",
            }[dispositions[0]],
            int(sum(counts.get(name, 0) for name in dispositions)),
        )

    st.subheader("Measures")
    measures = [
        *metrics.calculate_review_measures(state, period_ids),
        *metrics.calculate_timeliness_measures(state, start_date, end_date),
    ]
    median_days, closed_count = metrics.calculate_median_closure_days(
        state, start_date, end_date
    )
    show_measures(measures, median_days, closed_count)
    st.caption(
        f"Reviews and actions are counted by date, from {start_date} to "
        f"{end_date}. {int((state.flags['due_at'] > end_date).sum())} reviews "
        f"and {int((state.actions['due_at'] > end_date).sum())} actions are "
        "due after that, so they are left out."
    )
    comparison = show_comparison(state)

    st.subheader("Export")
    scope = f"Provider: {provider_id or 'both'}; period: {period_choice}"
    summary = metrics.build_summary(
        measures, median_days, closed_count, scope, DATA_LABEL
    )
    comparison.insert(0, "data_label", DATA_LABEL)
    comparison["note"] = CONSTRUCTED_NOTE
    summary_column, comparison_column = st.columns(2)
    summary_column.download_button(
        "Download measures (CSV)",
        summary.to_csv(index=False),
        "measures_summary.csv",
        "text/csv",
    )
    comparison_column.download_button(
        "Download comparison (CSV)",
        comparison.to_csv(index=False, float_format="%.1f"),
        "period_comparison.csv",
        "text/csv",
    )


def show_example_control(connection):
    st.sidebar.divider()
    st.sidebar.caption(
        "Adds invented reviews and fixes to flags nobody has reviewed. The "
        "scenario A to E records are left for you."
    )
    if st.sidebar.button("Load example reviews"):
        added_count = example_reviews.load_example_reviews(connection)
        st.session_state["notice"] = f"{added_count} example reviews added."
        st.rerun()


def show_reset_control(connection):
    st.sidebar.divider()
    is_confirmed = st.sidebar.checkbox(
        "I want to clear all decisions and actions"
    )
    if st.sidebar.button("Reset demonstration", disabled=not is_confirmed):
        database.reset_demonstration(connection)
        st.session_state["notice"] = "The original demonstration is restored."
        st.rerun()


PAGES = {
    "Records": show_records_page,
    "Rules": show_rules_page,
    "Review queue": show_review_page,
    "Corrective actions": show_actions_page,
    "Repeat problems": show_repeats_page,
    "Dashboard": show_dashboard_page,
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
        database.prepare(connection)
        page_name = st.sidebar.radio("Go to", list(PAGES))
        show_reset_control(connection)
        show_example_control(connection)
        PAGES[page_name](connection)


main()
