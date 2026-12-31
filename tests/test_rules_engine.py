"""Checks on rule scope, exceptions and flag results."""

import pytest

from generate_data import PROJECT_ROOT
from rules_engine import (
    MANUAL_REVIEW,
    NOT_APPLICABLE,
    PASS,
    POTENTIAL_FLAG,
    evaluate_encounters,
    evaluate_rule,
    load_rows,
)

DATA_DIRECTORY = PROJECT_ROOT / "data"


@pytest.fixture(scope="module")
def encounters():
    return load_rows(DATA_DIRECTORY / "encounters.csv")


@pytest.fixture(scope="module")
def rules():
    return load_rows(DATA_DIRECTORY / "rules.csv")


@pytest.fixture
def rules_by_id(rules):
    return {rule["rule_id"]: dict(rule) for rule in rules}


@pytest.fixture
def medicare_encounter():
    return {
        "encounter_id": "ENC-9001",
        "payer": "Medicare",
        "service_type": "Individual psychotherapy",
        "service_code": "90834",
        "service_date": "2026-06-01",
        "first_service_date": "2026-01-01",
        "session_start": "09:00",
        "session_end": "09:45",
        "total_minutes": "",
        "signature_present": "yes",
        "signer_credentials": "PhD",
        "attestation_on_file": "no",
        "assessment_date": "",
    }


@pytest.fixture
def mainecare_encounter(medicare_encounter):
    return {
        **medicare_encounter,
        "payer": "MaineCare",
        "service_type": "Individual outpatient therapy",
        "service_code": "DEMO-OPT",
        "assessment_date": "2026-01-15",
    }


def mark_text_as_checked(rule):
    return {**rule, "text_check": "checked"}


def test_total_time_alone_passes_for_medicare(medicare_encounter, rules_by_id):
    medicare_encounter.update(
        session_start="", session_end="", total_minutes="45"
    )
    result = evaluate_rule(medicare_encounter, rules_by_id["TIME-MCR"])
    assert result.outcome == PASS


def test_missing_time_creates_a_traceable_flag(medicare_encounter, rules_by_id):
    medicare_encounter.update(session_start="", session_end="")
    rule = rules_by_id["TIME-MCR"]
    result = evaluate_rule(medicare_encounter, rule)
    assert result.outcome == POTENTIAL_FLAG
    assert result.flag_id == "FLAG-9001-TIME-MCR"
    assert result.rule_version == rule["version"]
    assert "session_start" in result.fields_inspected


def test_attestation_exception_prevents_a_flag(medicare_encounter, rules_by_id):
    medicare_encounter.update(signature_present="no", attestation_on_file="yes")
    result = evaluate_rule(medicare_encounter, rules_by_id["SIG-MCR"])
    assert result.outcome == PASS
    assert result.flag_id is None


def test_psychoanalysis_is_outside_the_time_rule(
    medicare_encounter, rules_by_id
):
    medicare_encounter.update(
        service_type="Psychoanalysis", service_code="90845"
    )
    result = evaluate_rule(medicare_encounter, rules_by_id["TIME-MCR"])
    assert result.outcome == NOT_APPLICABLE


def test_rule_does_not_apply_before_its_effective_date(
    medicare_encounter, rules_by_id
):
    medicare_encounter["service_date"] = "2024-12-31"
    result = evaluate_rule(medicare_encounter, rules_by_id["TIME-MCR"])
    assert result.outcome == NOT_APPLICABLE


def test_rule_does_not_apply_to_another_payer(medicare_encounter, rules_by_id):
    result = evaluate_rule(medicare_encounter, rules_by_id["TIME-MCD"])
    assert result.outcome == NOT_APPLICABLE


def test_unverified_rule_text_goes_to_manual_review(
    mainecare_encounter, rules_by_id
):
    rule = {**rules_by_id["SIG-MCD"], "text_check": "pending_2026_text"}
    mainecare_encounter["signature_present"] = "no"
    result = evaluate_rule(mainecare_encounter, rule)
    assert result.outcome == MANUAL_REVIEW
    assert result.flag_id is None


@pytest.mark.parametrize(
    ("assessment_date", "expected_outcome"),
    [
        ("2026-01-31", PASS),
        ("2026-02-01", POTENTIAL_FLAG),
        ("", POTENTIAL_FLAG),
    ],
)
def test_assessment_window_boundary(
    mainecare_encounter, rules_by_id, assessment_date, expected_outcome
):
    mainecare_encounter["assessment_date"] = assessment_date
    rule = mark_text_as_checked(rules_by_id["ASMT-MCD"])
    result = evaluate_rule(mainecare_encounter, rule)
    assert result.outcome == expected_outcome


def test_flags_match_the_constructed_gaps(encounters, rules):
    """With every text marked as checked, flags equal the injected gaps."""
    families = {rule["rule_id"]: rule["check_family"] for rule in rules}
    results = evaluate_encounters(
        encounters, [mark_text_as_checked(rule) for rule in rules]
    )
    flagged = {
        (result.encounter_id, families[result.rule_id])
        for result in results
        if result.outcome == POTENTIAL_FLAG
    }
    expected = {
        (truth_row["encounter_id"], truth_row["check_family"])
        for truth_row in load_rows(DATA_DIRECTORY / "synthetic_truth.csv")
        if truth_row["true_state"] in ("deficiency", "false_alert")
    }
    assert flagged == expected


@pytest.mark.parametrize("case_id", list("ABCDE"))
def test_scenario_flags_match_expected_cases(encounters, rules, case_id):
    cases = [
        case
        for case in load_rows(DATA_DIRECTORY / "expected_cases.csv")
        if case["case_id"] == case_id
    ]
    assert cases
    families = {rule["rule_id"]: rule["check_family"] for rule in rules}
    results = evaluate_encounters(encounters, rules)
    for case in cases:
        flagged_families = [
            families[result.rule_id]
            for result in results
            if result.encounter_id == case["encounter_id"]
            and result.outcome == POTENTIAL_FLAG
        ]
        expected_families = (
            [case["check_family"]] if case["expected_flag"] == "yes" else []
        )
        assert flagged_families == expected_families
