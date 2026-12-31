"""Generate the fictional encounters used by the demonstration.

Every record is invented. Running this script twice with the same config
produces byte-identical CSV files.
"""

import argparse
import csv
import hashlib
import json
import random
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
CHECK_FAMILIES = ("session_time", "signature", "assessment")

ENCOUNTER_FIELDS = [
    "encounter_id",
    "provider_id",
    "period_id",
    "payer",
    "service_type",
    "service_code",
    "service_date",
    "first_service_date",
    "synthetic_document_ids",
    "session_start",
    "session_end",
    "total_minutes",
    "signature_present",
    "signer_credentials",
    "attestation_on_file",
    "assessment_date",
    "authorization_reference",
    "note_text",
    "other_document_note",
]
TRUTH_FIELDS = ["encounter_id", "check_family", "true_state"]
CASE_FIELDS = [
    "case_id",
    "encounter_id",
    "check_family",
    "injected_condition",
    "expected_flag",
    "expected_reviewer_outcome",
]

# (minimum, maximum) minutes published for each time-based code in A57520.
MEDICARE_CODE_MINUTES = {
    "90832": (16, 37),
    "90834": (38, 52),
    "90837": (53, 60),
}
CREDENTIALS = {"PROV-A": ["PhD", "PsyD", "LCSW"], "PROV-B": ["LCSW", "LCPC"]}
SESSION_TOPICS = [
    "coping skills for daily stress",
    "sleep routine and mood tracking",
    "communication with family",
    "planning for return to work",
    "managing worry in social settings",
]
EVIDENCE_ELSEWHERE = {
    "session_time": "Scheduling log in this record lists start and end times.",
    "signature": "Signed copy of this note is filed as a scanned document.",
    "assessment": "Dated assessment is filed under the intake documents.",
}

# Slot numbers are positions inside a provider and period group. They fall in
# the comparable range, so scenario records are eligible for their checks.
SCENARIOS = [
    ("A", "PROV-A", "P1", 0, None, "complete"),
    ("B", "PROV-A", "P1", 1, "session_time", "deficiency"),
    ("C", "PROV-A", "P1", 2, "signature", "false_alert"),
    ("D", "PROV-A", "P1", 3, "signature", "deficiency"),
    ("E", "PROV-A", "P1", 4, "session_time", "deficiency"),
    ("E", "PROV-A", "P1", 5, "session_time", "deficiency"),
    ("E", "PROV-A", "P2", 0, "session_time", "deficiency"),
]
EXPECTED_OUTCOMES = {
    "complete": ("no", "none"),
    "deficiency": ("yes", "confirmed"),
    "false_alert": ("yes", "dismissed"),
}


def load_config(config_path):
    return json.loads(Path(config_path).read_text(encoding="utf-8"))


def choose_gap_state(
    generator, gap_probability, outcome_share, allows_attestation
):
    """Pick the constructed truth for one check on one record."""
    if generator.random() >= gap_probability:
        return "complete"
    outcome_draw = generator.random()
    if outcome_draw < outcome_share["false_alert"]:
        return "false_alert"
    exception_limit = (
        outcome_share["false_alert"] + outcome_share["source_exception"]
    )
    if allows_attestation and outcome_draw < exception_limit:
        return "source_exception"
    return "deficiency"


def find_applicable_families(payer, is_comparable, is_recent_starter):
    """List the checks that apply, before any gap is introduced."""
    if payer == "Medicare":
        # 90845 is not time based but still needs a signed entry.
        return CHECK_FAMILIES[:2] if is_comparable else ("signature",)
    if not is_comparable:
        return ()
    return CHECK_FAMILIES[:2] if is_recent_starter else CHECK_FAMILIES


def build_encounter(
    config, generator, encounter_number, provider_id, period_id, slot
):
    """Build one record plus the constructed truth for each check."""
    payer = config["providers"][provider_id]["payer"]
    period = config["periods"][period_id]
    comparable_count = (
        config["records_per_group"] - config["non_comparable_per_group"]
    )
    is_comparable = slot < comparable_count
    is_recent_starter = (
        payer == "MaineCare"
        and comparable_count - config["recent_starters_per_group"]
        <= slot
        < comparable_count
    )

    period_start = date.fromisoformat(period["start"])
    period_days = (date.fromisoformat(period["end"]) - period_start).days
    service_date = period_start + timedelta(
        days=generator.randint(0, period_days)
    )
    window_days = config["assessment_window_days"]
    days_in_service = (
        generator.randint(0, window_days - 1)
        if is_recent_starter
        else generator.randint(window_days + 1, 300)
    )
    first_service_date = service_date - timedelta(days=days_in_service)

    if payer == "Medicare":
        if is_comparable:
            service_type = "Individual psychotherapy"
            service_code = generator.choice(sorted(MEDICARE_CODE_MINUTES))
            minutes = generator.randint(*MEDICARE_CODE_MINUTES[service_code])
        else:
            service_type, service_code = "Psychoanalysis", "90845"
            minutes = generator.randint(45, 60)
    else:
        service_type = (
            "Individual outpatient therapy"
            if is_comparable
            else "Crisis service"
        )
        service_code = "DEMO-OPT" if is_comparable else "DEMO-CRISIS"
        minutes = generator.randint(30, 60)

    session_start = datetime.combine(
        service_date, datetime.min.time()
    ) + timedelta(
        hours=generator.randint(8, 16),
        minutes=generator.choice([0, 15, 30, 45]),
    )
    session_end = session_start + timedelta(minutes=minutes)
    # Total time alone is accepted for Medicare, so some notes use only that.
    uses_total_only = payer == "Medicare" and generator.random() < 0.3

    encounter = {
        "encounter_id": f"ENC-{encounter_number:04d}",
        "provider_id": provider_id,
        "period_id": period_id,
        "payer": payer,
        "service_type": service_type,
        "service_code": service_code,
        "service_date": service_date.isoformat(),
        "first_service_date": first_service_date.isoformat(),
        "synthetic_document_ids": f"NOTE-{encounter_number:04d}",
        "session_start": (
            "" if uses_total_only else session_start.strftime("%H:%M")
        ),
        "session_end": (
            "" if uses_total_only else session_end.strftime("%H:%M")
        ),
        "total_minutes": str(minutes) if uses_total_only else "",
        "signature_present": "yes",
        "signer_credentials": generator.choice(CREDENTIALS[provider_id]),
        "attestation_on_file": "no",
        "assessment_date": "",
        "authorization_reference": (
            f"DEMO-AUTH-{encounter_number:04d}" if payer == "MaineCare" else ""
        ),
        "note_text": (
            f"Fictional note. {service_type} session on "
            f"{generator.choice(SESSION_TOPICS)}."
        ),
        "other_document_note": "",
    }
    if payer == "MaineCare" and not is_recent_starter:
        assessment_date = first_service_date + timedelta(
            days=generator.randint(0, window_days)
        )
        encounter["assessment_date"] = assessment_date.isoformat()

    applicable = find_applicable_families(
        payer, is_comparable, is_recent_starter
    )
    probabilities = config["constructed_gap_probability"][period_id]
    truth = {}
    for family in CHECK_FAMILIES:
        truth[family] = (
            choose_gap_state(
                generator,
                probabilities[family],
                config["gap_outcome_share"],
                # The attestation exception comes from CMS guidance only.
                family == "signature" and payer == "Medicare",
            )
            if family in applicable
            else "not_applicable"
        )
    return encounter, truth


def apply_gaps(encounter, truth):
    """Remove the documentation that the constructed truth says is missing."""
    evidence_notes = []
    for family, true_state in truth.items():
        if true_state in ("complete", "not_applicable"):
            continue
        if family == "session_time":
            for field in ("session_start", "session_end", "total_minutes"):
                encounter[field] = ""
        elif family == "signature":
            encounter["signature_present"] = "no"
            encounter["signer_credentials"] = ""
            if true_state == "source_exception":
                encounter["attestation_on_file"] = "yes"
        else:
            encounter["assessment_date"] = ""
        if true_state == "false_alert":
            evidence_notes.append(EVIDENCE_ELSEWHERE[family])
    if evidence_notes:
        encounter["synthetic_document_ids"] += (
            ";DOC-" + encounter["encounter_id"][-4:]
        )
        encounter["other_document_note"] = " ".join(evidence_notes)


def generate_dataset(config):
    """Return encounters, constructed truth and the scenario A to E cases."""
    generator = random.Random(config["random_seed"])
    scenario_lookup = {
        (provider_id, period_id, slot): (case_id, family, condition)
        for case_id, provider_id, period_id, slot, family, condition in SCENARIOS
    }
    encounters, truth_rows, case_rows = [], [], []
    for provider_id in config["providers"]:
        for period_id in config["periods"]:
            for slot in range(config["records_per_group"]):
                encounter, truth = build_encounter(
                    config,
                    generator,
                    len(encounters) + 1,
                    provider_id,
                    period_id,
                    slot,
                )
                scenario = scenario_lookup.get((provider_id, period_id, slot))
                if scenario:
                    case_id, family, condition = scenario
                    for other_family, true_state in truth.items():
                        if true_state != "not_applicable":
                            truth[other_family] = "complete"
                    if family:
                        truth[family] = condition
                    expected_flag, outcome = EXPECTED_OUTCOMES[condition]
                    case_rows.append(
                        {
                            "case_id": case_id,
                            "encounter_id": encounter["encounter_id"],
                            "check_family": family or "all",
                            "injected_condition": condition,
                            "expected_flag": expected_flag,
                            "expected_reviewer_outcome": outcome,
                        }
                    )
                apply_gaps(encounter, truth)
                encounters.append(encounter)
                truth_rows.extend(
                    {
                        "encounter_id": encounter["encounter_id"],
                        "check_family": family,
                        "true_state": true_state,
                    }
                    for family, true_state in truth.items()
                )
    case_rows.sort(key=lambda row: (row["case_id"], row["encounter_id"]))
    return encounters, truth_rows, case_rows


def write_csv(file_path, field_names, rows):
    with open(file_path, "w", newline="", encoding="utf-8") as csv_file:
        writer = csv.DictWriter(
            csv_file, fieldnames=field_names, lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


def calculate_checksum(file_path):
    return hashlib.sha256(Path(file_path).read_bytes()).hexdigest()


def read_build_commit():
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip()


def write_dataset(config, output_directory, rules_path):
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    encounters, truth_rows, case_rows = generate_dataset(config)
    outputs = {
        "encounters.csv": (ENCOUNTER_FIELDS, encounters),
        "synthetic_truth.csv": (TRUTH_FIELDS, truth_rows),
        "expected_cases.csv": (CASE_FIELDS, case_rows),
    }
    for file_name, (field_names, rows) in outputs.items():
        write_csv(output_directory / file_name, field_names, rows)

    metadata = {
        "data_label": config["data_label"],
        "random_seed": config["random_seed"],
        "generator_version": config["generator_version"],
        "rules_version": config["rules_version"],
        "periods": config["periods"],
        "parameters": config,
        "record_count": len(encounters),
        # The commit checked out when the data was generated.
        "build_commit": read_build_commit(),
        "file_checksums": {
            **{
                file_name: calculate_checksum(output_directory / file_name)
                for file_name in outputs
            },
            "rules.csv": calculate_checksum(rules_path),
        },
    }
    (output_directory / "metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=PROJECT_ROOT / "config.json")
    parser.add_argument("--output", default=PROJECT_ROOT / "data")
    arguments = parser.parse_args()
    metadata = write_dataset(
        load_config(arguments.config),
        arguments.output,
        PROJECT_ROOT / "data" / "rules.csv",
    )
    print(f"Generated {metadata['record_count']} fictional encounters.")
    for file_name, checksum in metadata["file_checksums"].items():
        print(f"{file_name}: {checksum}")


if __name__ == "__main__":
    main()
