# App Pilot - Slack connector bundle (ACF v2.1)

Proprietary - App Pilot internal use only.

This zip is everything one person needs to run, test and develop the **Slack**
connector: the shared framework (`acf/`), the connector (`connectors/slack/`), its offline
simulator, its tests and a scripted POC demo. Read `docs/HANDBOOK.pdf` (development & testing handbook for this connector) first.

## Run it in two minutes (no vendor account needed)
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest                                    # framework + slack tests
python poc/run_poc.py slack               # the scripted POC demo
acf run slack-lab list_privileged_accounts
acf run slack-lab list_account_groups -i account=li.wei@acme.example
acf run slack-lab add_to_group -i account=tom.ng@acme.example -i group=finance-team --apply
```
The lab keeps its state in `.acf/`. Delete that folder to reset it.

## Test against the real sandbox
1. Edit the `slack-sandbox` target in `targets.yaml` (URL or tenant, scope).
2. `cp .env.example .env` and fill in the sandbox secrets. Never commit `.env`.
3. `acf check slack-sandbox`, then follow the sandbox test plan in the handbook.
   Writes are dry-run until the target's policy says `mode: live`.

## What is in here
| Path | What |
|---|---|
| `connectors/slack/` | the connector: manifest, code, mappings, simulator, seed data, tests, README |
| `acf/` | the shared framework - **do not change it here**; raise framework changes with the framework owner so all bundles stay identical |
| `connectors/demo/` | the framework's reference connector, used by the framework tests |
| `poc/run_poc.py` | the scripted demo |
| `targets.yaml` | `demo`, `slack-lab` (offline) and `slack-sandbox` (real sandbox) |
| `registry.lock.json` | fingerprint of the reviewed connector code; CI runs `acf registry verify` |

## Before you hand back changes
`ruff check acf connectors tests poc`, `pytest`, `acf validate connectors/slack`,
`acf registry lock`, then send the changed `connectors/slack/` folder plus `registry.lock.json`.
