# Data dictionary

All values are fictional. Blank means the information is missing or does not
apply.

## `encounters.csv`

| Field                          | Meaning                                                                                          |
| ------------------------------ | ------------------------------------------------------------------------------------------------ |
| `encounter_id`                 | Unique record number, `ENC-0001` onward                                                          |
| `provider_id`                  | `PROV-A` (Florida, Puerto Rico and U.S. Virgin Islands; Medicare) or `PROV-B` (Maine, MaineCare) |
| `period_id`                    | `P1` or `P2`                                                                                     |
| `payer`                        | `Medicare` or `MaineCare`                                                                        |
| `service_type`, `service_code` | Service provided. `DEMO-` codes are invented.                                                    |
| `service_date`                 | Date of the session                                                                              |
| `first_service_date`           | Date the client started services                                                                 |
| `synthetic_document_ids`       | Fictional documents in the record, split by `;`                                                  |
| `session_start`, `session_end` | Session times, 24-hour clock                                                                     |
| `total_minutes`                | Total time, used by some Medicare records instead of times                                       |
| `signature_present`            | `yes` or `no`                                                                                    |
| `signer_credentials`           | Credentials shown beside the signature                                                           |
| `attestation_on_file`          | `yes` when the author attested a missing signature                                               |
| `assessment_date`              | Date of the Comprehensive Assessment                                                             |
| `authorization_reference`      | Invented reference, shown for context only                                                       |
| `note_text`                    | Short fictional note                                                                             |
| `other_document_note`          | Evidence a reviewer can find elsewhere in the record                                             |

## `rules.csv`

One row per check and payer: its source, version, effective date, scope,
condition, exception and reviewer role. `approval_status` shows who approved the rule.
`text_check` shows whether the current source text has been read.

## `synthetic_truth.csv` and `expected_cases.csv`

Test files only. The app never reads them to raise or decide a flag.
`true_state` is `complete`, `deficiency`, `false_alert`, `source_exception` or
`not_applicable`. `expected_cases.csv` lists scenarios A to E.

## `example_reviews.csv`

Invented reviews, fixes and closure checks, built from the constructed truth by
`example_reviews.py`. The app loads them only when someone chooses **Load example
reviews**. They fill the dashboard and are not evidence that the checks are
accurate.

## `metadata.json`

Seed, versions, parameters, file checksums and the commit that was checked out
when the data was generated.
