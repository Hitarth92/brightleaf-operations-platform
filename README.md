# Brightleaf Market: multi-store operations platform

Integrates with each store's file-only in-store hub (`outbox/` and `inbox/` folders): imports transaction logs exactly once, shows the business day live, reconciles the money against the hub's own summaries, manages prices centrally and sends change files, and uses AI for supplier-invoice capture and a daily loss-prevention summary. A standalone Python hub simulator lets the whole loop run without hardware.

| Where | What |
|---|---|
| `app/` | Platform backend (FastAPI): connector, parsers, importer, reconciliation, price changes, accounts, invoices, loss prevention |
| `simulator/hub_sim.py` | The hub simulator (standard library only, shares no code with the platform) |
| `web/` | React + TypeScript web app (Vite, Recharts) |
| `migrations/` | SQL migrations (applied automatically at startup) |
| `eval/` | Invoice extraction evaluation: ground truth, matching truth, results |
| `tests/` | 75 automated tests (parsers, idempotency, reconciliation, simulator, price loop, invoices, loss prevention) |
| `docs/` | ER diagram, duplicate-detection note, reconciliation rules, AI design, technical summary, demo script, OpenAPI |

Read first: [`docs/TECHNICAL_SUMMARY.md`](docs/TECHNICAL_SUMMARY.md). Demo script: [`docs/DEMO.md`](docs/DEMO.md).

## Setup

Prerequisites: PostgreSQL 14+, [`uv`](https://docs.astral.sh/uv/) (it installs Python 3.12 or 3.13), Node 20+, `poppler-utils` (`pdftotext`, used by the offline invoice reader). The data package is expected next to this folder (`../data_package`); change `MASTER_DIR`, `BUSINESS_ACCOUNTS_CSV` and `INVOICES_DIR` in `.env` if it lives elsewhere. The provided files are never modified.

```bash
# 1. database (once, as a PostgreSQL superuser)
sudo -u postgres psql -c "CREATE ROLE brightleaf LOGIN PASSWORD 'choose-a-password' CREATEDB;" -c "CREATE DATABASE brightleaf OWNER brightleaf;"
#    the role must be able to log in over TCP with a password (pg_hba.conf: host brightleaf brightleaf 127.0.0.1/32 scram-sha-256)

# 2. configuration (never commit .env)
cp .env.example .env        # then put your password in DATABASE_URL

# 3. dependencies and web app
uv sync
(cd web && npm install && npm run build)

# 4. run: platform + web app (applies migrations, loads master data, starts the folder watcher)
.venv/bin/uvicorn app.main:app --port 8100         # open http://localhost:8100
```
Port 8100 is only a default; use any free port.

### Run the simulator
```bash
.venv/bin/python simulator/hub_sim.py run --reset --day-seconds 8      # replay the package, one business day per 8 seconds
.venv/bin/python simulator/hub_sim.py reemit TLOG_BL01_000040.xml      # re-emit a file already sent (written as ...-1.xml, like the hub's own repeat)
.venv/bin/python simulator/hub_sim.py damage TLOG_BL01_000040.xml      # emit a truncated copy
.venv/bin/python simulator/hub_sim.py pricelist BL01                   # export the current price list
.venv/bin/python simulator/hub_sim.py status                           # also: pause | resume
```
`--day-seconds 0` emits everything at once. The simulator replays in the order of the timestamps *inside* the files (file modification times in the package are all identical and carry no information). It keeps running when the platform is stopped, keeps its state in `runtime/hub/sim_state.json` (so it can be restarted too), validates change files against the spec (E301, E302, E312, E315, E318, E320, E321, E330, E331, E410, ALREADY_APPLIED), writes `ACK_` / `REJ_` files, and logs to `runtime/hub/simulator.log`. Several simulators can run side by side with `HUB_SIM_PORT`.

### Scripted checks of the live system
```bash
.venv/bin/python scripts/demo_flow.py        # bulk change, rejection, fix and re-send, re-emitted and damaged files (needs platform + simulator running)
.venv/bin/python scripts/restart_demo.py     # kills the platform mid-replay, restarts it, proves catch-up with no duplicates (self-contained, ~2 min)
```

## AI configuration
All settings come from environment variables (see `.env.example`); no key is committed.

| `AI_PROVIDER` | Needs | Reads |
|---|---|---|
| `local` (default) | nothing (`pdftotext`) | text PDFs only; photos and scans go to manual entry |
| `anthropic` | `ANTHROPIC_API_KEY` (optional `ANTHROPIC_MODEL`, default `claude-sonnet-5-5`) | PDFs, photos, scans |
| `gemini` | `GEMINI_API_KEY` (optional `GEMINI_MODEL`) | PDFs, photos, scans |

The model is used only to read text (invoices) and to word findings (loss prevention). Every total, unit cost and margin is computed in code; model output is validated against a schema, retried once with the error, and falls back (manual entry / code-written summary). Evaluation: `python -m eval.run_eval --provider local` (or `anthropic`, `gemini`) writes `eval/results_<provider>.md`. `--provider fixture` feeds the ground truth in and so only checks the validators and matcher.

## Tests
```bash
.venv/bin/python -m pytest -q       # ~4 minutes, 75 tests
```
Tests run in their own PostgreSQL schema (`brightleaf_test`) with a temporary hub folder, so they never touch live data or the live folders.

## Assumptions
- **Store from invoice**: Riverside = BL01 and Old Town = BL02, taken from the Bill-To block; the reviewer can change it.
- **Prices are per store** (two items differ between the stores); the imported price list is the baseline and earlier ACKs are not replayed on top of it.
- **Business date** is always the batch header's `businessDate`; hours on the dashboard use the transaction start time in store-local time.
- **Average basket** = net sales / completed sales (refunds and cancelled sales excluded from the divisor).
- **Spec gaps** filled by assumption: change-file names are `CHG_<store>_<changeId>.xml`; an `ALREADY_APPLIED` answer is written to a new `ACK_..-dupN.xml` (not over the original ACK); error-order for several problems on one item is E312, E315, E318, E320, E321, E330/E331; E410 is raised for any element other than `ChangeFile`, `Items`, `Item`.
- **Business accounts are read-only towards the hub** (E410): charges come from the hub's data; payments and statements live in the platform only, and are labelled as such.
- A change id is `CHG-<today's date>-<n>` per store, allocated in the database before the file is written.

## Known limitations (honest list)
- **No live AI calls were made.** No API key was available. The Claude and Gemini adapters are tested against fake HTTP transports (request shape, schema validation, retry, fallback) but not against the real services. The photos and the scanned PDF are therefore **not extracted** by the default provider (3 of 6 invoices; see `eval/results_local.md`). The handwritten Greenline correction and the Cascade total error are caught by the validators regardless (shown with the ground truth in `eval/results_fixture.md`).
- **Ask-your-stores (5B) is not built**; 5C was chosen. Bonus features not built: login and roles, Docker Compose, CSV/Excel export, monthly margin view, new-item suggestions. Automated tests were built.
- A re-sent hub *summary* with different content is ignored (the first is kept) rather than versioned.
- The dashboard's hour buckets use the start time of a transaction; one that spans an hour boundary counts in the hour it started.
- The simulator polls the inbox every second (the real hub polls every 30 s).
- The matcher is fuzzy-token based, not embeddings; four abbreviated lines ("WHL MILK 1/2G", "2% MILK 1/2G", "CRM CHS 8Z", "BAN BREAD LOAF 10SL") are correctly ranked first but deliberately left as "uncertain" for a human to confirm.
- No authentication: anyone who can reach the port can use the app.
- The web bundle is a single 580 KB file (no code splitting).
- The invoice file preview for PDFs relies on the browser's built-in PDF viewer.
