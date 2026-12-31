"""Check fictional encounters against the documented rules.

The engine only suggests possible gaps. It never confirms a deficiency and
never reads the test files that hold the constructed truth.
"""

import csv
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

NOT_APPLICABLE = "not_applicable"
MANUAL_REVIEW = "manual_review"
PASS = "pass"
POTENTIAL_FLAG = "potential_flag"

ASSESSMENT_WINDOW_DAYS = 30


@dataclass(frozen=True)
class CheckResult:
    """The outcome of one rule on one encounter, with its reasoning."""

    encounter_id: str
    rule_id: str
    rule_version: str
    outcome: str
    fields_inspected: tuple
    explanation: str

    @property
    def flag_id(self):
        """Stable identifier, so the same gap always gets the same flag."""
        if self.outcome != POTENTIAL_FLAG:
            return None
        return f"FLAG-{self.encounter_id.removeprefix('ENC-')}-{self.rule_id}"


def load_rows(file_path):
    with open(file_path, newline="", encoding="utf-8") as csv_file:
        return list(csv.DictReader(csv_file))


def check_session_time(encounter, rule):
    has_start_and_end = bool(
        encounter["session_start"] and encounter["session_end"]
    )
    if rule["payer"] == "Medicare":
        fields = ("session_start", "session_end", "total_minutes")
        if has_start_and_end or encounter["total_minutes"]:
            return PASS, fields, "Session time is documented."
        return (
            POTENTIAL_FLAG,
            fields,
            "No start and end times or total time were found.",
        )
    fields = ("session_start", "session_end")
    if has_start_and_end:
        return PASS, fields, "Start and end times are documented."
    return POTENTIAL_FLAG, fields, "Start or end time was not found."


def check_signature(encounter, rule):
    is_signed = encounter["signature_present"] == "yes"
    if rule["payer"] == "Medicare":
        fields = ("signature_present", "attestation_on_file")
        if is_signed:
            return PASS, fields, "The entry is signed."
        if encounter["attestation_on_file"] == "yes":
            return PASS, fields, "Exception met: author attestation on file."
        return (
            POTENTIAL_FLAG,
            fields,
            "No signature or author attestation was found.",
        )
    fields = ("signature_present", "signer_credentials")
    if is_signed and encounter["signer_credentials"]:
        return PASS, fields, "Signature and credentials are documented."
    return POTENTIAL_FLAG, fields, "Signature or credentials were not found."


def check_assessment(encounter, rule):
    fields = ("first_service_date", "service_date", "assessment_date")
    first_service_date = date.fromisoformat(encounter["first_service_date"])
    service_date = date.fromisoformat(encounter["service_date"])
    if (service_date - first_service_date).days <= ASSESSMENT_WINDOW_DAYS:
        return (
            NOT_APPLICABLE,
            fields,
            "The assessment window was still open on the service date.",
        )
    if not encounter["assessment_date"]:
        return POTENTIAL_FLAG, fields, "No assessment date was found."
    assessment_date = date.fromisoformat(encounter["assessment_date"])
    if (assessment_date - first_service_date).days > ASSESSMENT_WINDOW_DAYS:
        return (
            POTENTIAL_FLAG,
            fields,
            "The assessment is dated after the 30-day window.",
        )
    return PASS, fields, "The assessment is dated within the 30-day window."


CHECKS = {
    "session_time": check_session_time,
    "signature": check_signature,
    "assessment": check_assessment,
}


def find_scope_problem(encounter, rule):
    """Explain why a rule does not cover an encounter, or return None."""
    if encounter["payer"] != rule["payer"]:
        return ("payer",), f"The rule covers {rule['payer']} only."
    covered_services = rule["service_scope"].split(", ")
    if (
        encounter["service_code"] not in covered_services
        and encounter["service_type"] not in covered_services
    ):
        return (
            ("service_type", "service_code"),
            "The rule does not cover this service.",
        )
    if date.fromisoformat(encounter["service_date"]) < date.fromisoformat(
        rule["effective_date"]
    ):
        return (
            ("service_date",),
            "The service took place before the rule version took effect.",
        )
    return None


def evaluate_rule(encounter, rule):
    """Apply one rule to one encounter: scope first, then the check."""
    scope_problem = find_scope_problem(encounter, rule)
    if scope_problem:
        outcome = NOT_APPLICABLE
        fields, explanation = scope_problem
    else:
        outcome, fields, explanation = CHECKS[rule["check_family"]](
            encounter, rule
        )
        if outcome != NOT_APPLICABLE and rule["text_check"] != "checked":
            outcome = MANUAL_REVIEW
            explanation = (
                "The current rule text has not been verified, so no "
                "automatic result is given."
            )
    return CheckResult(
        encounter_id=encounter["encounter_id"],
        rule_id=rule["rule_id"],
        rule_version=rule["version"],
        outcome=outcome,
        fields_inspected=fields,
        explanation=explanation,
    )


def evaluate_encounters(encounters, rules):
    return [
        evaluate_rule(encounter, rule)
        for encounter in encounters
        for rule in rules
    ]


def main():
    data_directory = PROJECT_ROOT / "data"
    results = evaluate_encounters(
        load_rows(data_directory / "encounters.csv"),
        load_rows(data_directory / "rules.csv"),
    )
    print("Synthetic demonstration data: not real clinical results.")
    outcome_counts = Counter(
        (result.rule_id, result.outcome) for result in results
    )
    for (rule_id, outcome), count in sorted(outcome_counts.items()):
        print(f"{rule_id:<10}{outcome:<16}{count:>5}")


if __name__ == "__main__":
    main()
