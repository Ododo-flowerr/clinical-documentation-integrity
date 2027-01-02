# Clinical Documentation Integrity Monitoring

A demonstration that finds possible gaps in therapy records, sends them to a
person for review and tracks corrections.

> Synthetic demonstration data: not real clinical results.

## Status

All seven parts of the app work: records, rules, flags, reviews, corrective
actions, repeat problems and the dashboard.

## Setup

Requires Python 3.10 or later.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python generate_data.py
pytest
streamlit run app.py
```

## Try the demonstration

Use **Load example reviews** to fill the dashboard with invented activity. The
records for scenarios A to E are left for you to review. **Reset demonstration**
restores the original data.

## Documents

- [Technical design (D1)](docs/D1-technical-design.md)
- [Source register](docs/source-register.md)
- [Data dictionary](docs/data-dictionary.md)

## Contributions

- Project owner: Ododoade Idowu Adewuyi
- Advisory support: Axivera Advisory LLC
