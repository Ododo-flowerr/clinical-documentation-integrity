"""Checks on the fictional dataset."""

import csv
from collections import Counter
from datetime import date

import pytest

from generate_data import (
    MEDICARE_CODE_MINUTES,
    PROJECT_ROOT,
    calculate_checksum,
    generate_dataset,
    load_config,
    write_dataset,
)

DATA_DIRECTORY = PROJECT_ROOT / "data"
DATASET_FILES = ("encounters.csv", "synthetic_truth.csv", "expected_cases.csv")


def read_rows(file_path):
    with open(file_path, newline="", encoding="utf-8") as csv_file:
        return list(csv.DictReader(csv_file))


@pytest.fixture(scope="module")
def config():
    return load_config(PROJECT_ROOT / "config.json")


@pytest.fixture(scope="module")
def dataset(config):
    return generate_dataset(config)


@pytest.fixture(scope="module")
def encounters_by_id(dataset):
    return {encounter["encounter_id"]: encounter for encounter in dataset[0]}


def test_each_group_has_the_planned_record_count(config, dataset):
    group_counts = Counter(
        (encounter["provider_id"], encounter["period_id"])
        for encounter in dataset[0]
    )
    assert len(group_counts) == 4
    assert set(group_counts.values()) == {config["records_per_group"]}


def test_encounter_ids_are_unique(dataset, encounters_by_id):
    assert len(encounters_by_id) == len(dataset[0])


def test_each_used_check_has_150_eligible_records(dataset, encounters_by_id):
    eligible_counts = Counter()
    for truth_row in dataset[1]:
        if truth_row["true_state"] != "not_applicable":
            encounter = encounters_by_id[truth_row["encounter_id"]]
            eligible_counts[
                encounter["provider_id"],
                encounter["period_id"],
                truth_row["check_family"],
            ] += 1
    assert len(eligible_counts) == 10
    assert min(eligible_counts.values()) >= 150


def test_service_dates_fall_inside_their_period(config, dataset):
    for encounter in dataset[0]:
        period = config["periods"][encounter["period_id"]]
        assert period["start"] <= encounter["service_date"] <= period["end"]


def test_periods_start_after_every_rule_takes_effect(config):
    latest_effective_date = max(
        date.fromisoformat(rule["effective_date"])
        for rule in read_rows(DATA_DIRECTORY / "rules.csv")
    )
    for period in config["periods"].values():
        assert date.fromisoformat(period["start"]) > latest_effective_date


def test_medicare_session_length_matches_service_code(dataset):
    for encounter in dataset[0]:
        limits = MEDICARE_CODE_MINUTES.get(encounter["service_code"])
        if limits is None:
            continue
        if encounter["total_minutes"]:
            minutes = int(encounter["total_minutes"])
        elif encounter["session_start"]:
            start_hour, start_minute = map(
                int, encounter["session_start"].split(":")
            )
            end_hour, end_minute = map(int, encounter["session_end"].split(":"))
            minutes = (end_hour - start_hour) * 60 + end_minute - start_minute
        else:
            continue
        assert limits[0] <= minutes <= limits[1]


def test_gaps_in_records_match_the_truth_file(dataset, encounters_by_id):
    for truth_row in dataset[1]:
        encounter = encounters_by_id[truth_row["encounter_id"]]
        has_gap = truth_row["true_state"] in (
            "deficiency",
            "false_alert",
            "source_exception",
        )
        if truth_row["true_state"] == "not_applicable":
            continue
        if truth_row["check_family"] == "session_time":
            is_missing = not (
                encounter["total_minutes"]
                or (encounter["session_start"] and encounter["session_end"])
            )
        elif truth_row["check_family"] == "signature":
            is_missing = encounter["signature_present"] == "no"
        else:
            is_missing = not encounter["assessment_date"]
        assert is_missing == has_gap


def test_attestation_exception_is_medicare_only(dataset):
    attested = [
        encounter
        for encounter in dataset[0]
        if encounter["attestation_on_file"] == "yes"
    ]
    assert attested
    assert {encounter["payer"] for encounter in attested} == {"Medicare"}


def test_scenarios_a_to_e_are_present(dataset):
    assert {case["case_id"] for case in dataset[2]} == set("ABCDE")


def test_scenario_e_repeats_across_both_periods(dataset, encounters_by_id):
    period_ids = [
        encounters_by_id[case["encounter_id"]]["period_id"]
        for case in dataset[2]
        if case["case_id"] == "E"
    ]
    assert Counter(period_ids) == {"P1": 2, "P2": 1}


def test_regeneration_matches_the_committed_files(config, tmp_path):
    write_dataset(config, tmp_path, DATA_DIRECTORY / "rules.csv")
    for file_name in DATASET_FILES:
        assert calculate_checksum(tmp_path / file_name) == calculate_checksum(
            DATA_DIRECTORY / file_name
        )


def test_a_different_seed_changes_the_dataset(config, dataset):
    other_dataset = generate_dataset({**config, "random_seed": 1})
    assert other_dataset[0] != dataset[0]


def test_record_count_can_be_changed(config):
    larger_dataset = generate_dataset({**config, "records_per_group": 300})
    assert len(larger_dataset[0]) == 1200
