# Clinical Documentation Integrity Monitoring

A demonstration that finds possible gaps in therapy records, sends them to a
person for review and tracks corrections.

> Synthetic demonstration data: not real clinical results.

## Status

Records, rules and review screens work. Corrective actions, repeat problems and
the dashboard are next.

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

## Documents

- [Technical design (D1)](docs/D1-technical-design.md)
- [Source register](docs/source-register.md)
- [Data dictionary](docs/data-dictionary.md)

## Contributions

- Project owner: Ododoade Idowu Adewuyi
- Advisory support: Axivera Advisory LLC
- Code and draft documents: written by Claude, an AI assistant
- Review and commits: Ododoade Idowu Adewuyi
