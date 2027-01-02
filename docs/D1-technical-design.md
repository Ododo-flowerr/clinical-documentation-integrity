# Documentation Integrity Monitoring: Technical Design and Evaluation Specifications

**D1, initial specification, version 0.1 (draft for approval)**

> Synthetic demonstration data: not real clinical results.

## 1. Problem and use case

Therapy records can lack information needed to support payment. This prototype
shows one way to find possible gaps, have a person review them, correct them and
track repeats. The use case is individual outpatient psychotherapy in two
fictional settings.

The prototype does not decide medical necessity, coding, compliance, fraud or
payment.

## 2. Rules

| Check                    | Medicare (Provider A) | MaineCare (Provider B) |
| ------------------------ | --------------------- | ---------------------- |
| Session time             | `TIME-MCR`            | `TIME-MCD`             |
| Signature                | `SIG-MCR`             | `SIG-MCD`              |
| Comprehensive Assessment | Not applicable        | `ASMT-MCD`             |

Sources, versions and exceptions are in `data/rules.csv`. Open questions are in
`docs/source-register.md`.

For each encounter the engine checks payer, service, service date and rule
version, in that order. It then returns one result:

| Result         | When                                                     |
| -------------- | -------------------------------------------------------- |
| Not applicable | The rule does not cover the payer, service or date       |
| Manual review  | The rule's current text is unverified or disputed        |
| Pass           | The information is present, or a listed exception is met |
| Potential flag | The rule applies and the information is missing          |

A potential flag is never counted as a confirmed deficiency automatically.

## 3. Review states

| From       | Decision                | To                                         |
| ---------- | ----------------------- | ------------------------------------------ |
| Unreviewed | Confirmed               | Confirmed deficiency; action allowed       |
| Unreviewed | Dismissed               | Closed as false alert                      |
| Unreviewed | Not applicable          | Closed as false alert (rule did not apply) |
| Unreviewed | More information needed | Pending; can be decided later              |

Every decision needs a reviewer, reason and date.

## 4. Corrective actions

Only confirmed deficiencies can have an action. States run `open`, `corrected`,
`verified closed`. Closure needs evidence and a verifier who is not the action
owner. The verifier can also send a fix back to `open` with a reason. The
original record is never changed.

An append-only `audit_events` table records each change: time, person, item,
previous state, new state and reason.

## 5. Measures

| Measure                     | Formula                                                                                                             |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Confirmed deficiency rate   | Confirmed findings / eligible comparable encounters x 100. One encounter can have several findings.                 |
| Targeted deficiency rate    | Encounters with a confirmed finding of one type / eligible comparable encounters x 100. Each encounter counts once. |
| Before and after difference | Period 2 targeted rate minus Period 1 targeted rate, same provider, service and rule version                        |
| False alert rate            | (Dismissed + not applicable) / (confirmed + dismissed + not applicable). Unreviewed and pending flags are excluded. |
| Record completeness         | Eligible encounters meeting every applicable check / eligible evaluated encounters                                  |
| Timely review rate          | Reviews completed by their due date / reviews due in the period. Overdue reviews stay in the denominator.           |
| Verified closure rate       | Verified closed actions / actions due in the period                                                                 |
| Median resolution time      | Median days from assignment to verified closure, closed actions only                                                |

Counting rules:

- Deficiency, false alert and completeness measures use the service period of
  each record. Timely review and closure measures use what was due between the
  start and end of the reporting window. The screen shows how many items fall due
  after the window and are left out.
- A record is complete when every check passed or its flag was dismissed or ruled
  not applicable. An undecided flag means it is not yet counted as complete.
- Before and after comparisons need at least 150 eligible records per period.
- Median resolution time covers actions closed inside the window.

A recurring deficiency is two or more confirmed findings for the same rule,
provider and service type within the simulated periods.

## 6. Synthetic data

- 800 encounters: 200 per provider and period.
- Period 1 is May to July 2026. Period 2 is August to October 2026.
- Both start after every rule's effective date.
- At least 150 eligible records per provider and period for each check used.
- Fixed seed `20261230`. The same config rebuilds identical CSV files.
- The lower gap rate in Period 2 is constructed to exercise the comparison. It
  is not an observed improvement.

Example reviewer activity is also generated from the constructed truth. It shows
how the dashboard behaves and is not evidence of accuracy. Scenario records are
left out of it.

## 7. Test plan

Scenarios A to E follow the project scope. Tests F (timely review) and G (restart and reset) complete the set. Expected outcomes
are in `data/expected_cases.csv`.

## 8. Limits and later use

Results show that the method runs as designed. They do not show accuracy on real
records, clinical benefit, savings or provider adoption. Real use would need
provider approval, qualified reviewers, privacy safeguards, validated rules and
a separate evaluation.

## 9. Decisions waiting for approval

1. The reviewer's qualifications, as they should appear in the documents.
2. How "Not applicable" and "More information needed" are counted.
