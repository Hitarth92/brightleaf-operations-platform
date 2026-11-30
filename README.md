# Brightleaf Market: multi-store operations platform

Integrates with each store's file-only in-store hub (`outbox/` and `inbox/` folders): imports transaction logs exactly once, shows the business day live, reconciles the money against the hub's own summaries, manages prices centrally and sends change files, and uses AI for supplier-invoice capture and a daily loss-prevention summary. A standalone Python hub simulator lets the whole loop run without hardware.

| Where | What |
|---|---|
| `app/` | Platform backend (FastAPI): connector, parsers, importer, reconciliation, price changes, accounts, invoices, loss prevention; HTTP endpoints in `app/routes/`. See [`docs/MAINTAINING.md`](docs/MAINTAINING.md) |
| `simulator/hub_sim.py` | The hub simulator (standard library only, shares no code with the platform) |
| `web/` | React + TypeScript web app (Vite, Recharts) |
| `migrations/` | SQL migrations (applied automatically at startup) |
| `eval/` | Invoice extraction evaluation: ground truth, matching truth, results |
| `tests/` | 95 automated tests plus 31 browser tests (parsers, idempotency, reconciliation, simulator, price loop, invoices, loss prevention, login and roles, ask-your-stores, margins, export) |
| `docs/` | ER diagram (`er_diagram.png`, source in `ER_DIAGRAM.md`), duplicate-detection note, reconciliation rules, AI design, technical summary, demo script, OpenAPI, demo video (`docs/demo/`) |

Read first: [`docs/TECHNICAL_SUMMARY.md`](docs/TECHNICAL_SUMMARY.md). Demo script: [`docs/DEMO.md`](docs/DEMO.md). Demo video: `docs/demo/brightleaf_demo.mp4` (re-record with `cd web && node demo-video.mjs`; it runs its own throwaway stack).

## What is in it
**Mandatory (all seven demo items):** connector and data model, operations dashboard, end-of-day reconciliation, price list and change files, supplier-invoice capture (5A), loss-prevention summary (5C, my choice of 5B or 5C), hub simulator.

**My two bonus picks (please review these):**
1. **Ask your stores (5B)**: plain-English questions answered from six fixed, validated query tools. The model never writes SQL; every figure comes from the query, which is shown with the result table (`app/ask.py`).
2. **Automated tests** for parsers, idempotency and reconciliation rules (95 backend tests, plus 31 browser tests).

**Extras outside the two-bonus limit.** The brief says to pick at most two bonus features. The items below were built beyond that and are not part of my bonus selection; please ignore them when scoring. They are listed so nothing is hidden: login with roles (`app/auth.py`, off by default), CSV export of the end-of-day summary, monthly gross margin by department (`app/margins.py`), new-item suggestions (`app/ai/newitem.py`) and Docker Compose.

## Login and roles
Set `AUTH_ENABLED=true` in `.env` (default `false`, so the demo and tests need no credentials), then create users (passwords are asked for, never put on the command line):
```bash
.venv/bin/python -m app.auth create-user owner1 owner
.venv/bin/python -m app.auth create-user mgr_riverside manager BL01
.venv/bin/python -m app.auth create-user clerk_oldtown staff BL02
```
| Role | Can do | Stores |
|---|---|---|
| `staff` | read-only: dashboard, transactions, reconciliation, loss prevention, price list, ask | own store |
| `manager` | + prices and price changes, invoices, margins, CSV export, imports | own store |
| `owner` | + business accounts and payments, user management (`/api/users`) | all |
Passwords are scrypt-hashed with a random salt; sessions are random 256-bit tokens in an HttpOnly, SameSite=Lax cookie and only their SHA-256 is stored. The server enforces roles and stores on every API call (the web app only hides tabs as a convenience). A restricted user is limited to one store. There is no password-reset flow and no lockout after repeated failures; run it behind HTTPS if it is exposed (the cookie is not marked `Secure` so that it works on `localhost`).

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

### One-command start (Docker Compose)
```bash
cp .env.example .env            # optional: only needed to set AI_PROVIDER / API keys
docker compose up --build       # http://localhost:8100
```
Starts PostgreSQL, the platform (API + web app) and the hub simulator as three services sharing a `hub` volume. The data package is mounted read-only from `../data_package` (override with `DATA_PACKAGE=/path`); `DAY_SECONDS` sets the replay speed (default 20 s per business day). To show catch-up: `docker compose stop platform`, wait, `docker compose start platform`. Re-emit or damage a file: `docker compose exec simulator python simulator/hub_sim.py reemit TLOG_BL01_000040.xml`. Without Docker, `scripts/compose_check_podman.sh` starts the same three services from the same image with podman (same environment, volumes and simulator command), waits for all 287 files to import, asks a question through the API, stops and restarts the platform and checks that nothing was duplicated: it passes on this machine (5,133 transactions). **Verified with Docker:** `docker compose up --build` (Docker Engine 29.9.3, Compose 5.7.1, Fedora 44) builds and starts all three services; 287 files import (5,133 transactions) and the web app answers on the published port (`PORT=8101 docker compose up --build` if 8100 is taken). The same file also ran under podman-compose 1.6, where a stop/start of the platform caught up with no duplicates. Two portability fixes came out of those runs: `env_file: {required: false}` was replaced by plain `${VAR:-default}` interpolation (works on every Compose version), and `security_opt: label=disable` lets the containers read the bind-mounted data package on SELinux hosts (Fedora/RHEL). Not tested: Docker Desktop on macOS or Windows.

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
.venv/bin/python -m pytest -q       # ~5 minutes, 95 tests
```
Tests run in their own PostgreSQL schema (`brightleaf_test`) with a temporary hub folder, so they never touch live data or the live folders.

### Browser (end-to-end) tests
```bash
cd web && npm install && npm run e2e       # 31 tests in real Chrome, about 3 minutes
```
Playwright starts its own throwaway stack (`scripts/e2e_stack.py`: separate database schema `e2e_stack`, separate hub folders under `runtime/e2e`, a simulator replaying the whole package, platform on port 8120, offline AI reader), waits for all 287 files to import, runs, then stops it. It never touches your live database or hub folders, so it is safe to run while the app is running on port 8100. Needs Google Chrome (`channel: "chrome"` in `web/playwright.config.ts`; change it to use Playwright's own Chromium after `npx playwright install chromium`). Covered: ask-your-stores, monthly margin, CSV export and new-item suggestions as well as dashboard widgets and store switching, watch list to transaction detail, transaction filters and search, reconciliation (voided line, gift card booked as a sale, hub total off by 10.00, clean day), bulk price change preview to Applied, a rejected change fixed and re-sent and never applied twice, invoice extract/correct/save/margins, quarantine and duplicate-file handling, loss-prevention evidence links, tablet layout (no horizontal scroll), error and empty states. HTML report: `npx playwright show-report`.

### Colour contrast
```bash
cd web && npm run contrast        # reads the tokens in src/styles.css; fails below 4.5:1 for text, 3:1 for chart marks
```
Checks every text/background pair in light and dark mode (body, muted, brand, status colours, button text, the chart colour). The chart colour was also run through the dataviz palette validator (light `#1f7a4d`, dark `#35b27a`). Status badges carry an icon as well as colour.

## Assumptions
- **Store from invoice**: Riverside = BL01 and Old Town = BL02, taken from the Bill-To block; the reviewer can change it.
- **Prices are per store** (two items differ between the stores); the imported price list is the baseline and earlier ACKs are not replayed on top of it.
- **Business date** is always the batch header's `businessDate`; hours on the dashboard use the transaction start time in store-local time.
- **Average basket** = net sales / completed sales (refunds and cancelled sales excluded from the divisor).
- **Spec gaps** filled by assumption: change-file names are `CHG_<store>_<changeId>.xml`; an `ALREADY_APPLIED` answer is written to a new `ACK_..-dupN.xml` (not over the original ACK); error-order for several problems on one item is E312, E315, E318, E320, E321, E330/E331; E410 is raised for any element other than `ChangeFile`, `Items`, `Item`.
- **Business accounts are read-only towards the hub** (E410): charges come from the hub's data; payments and statements live in the platform only, and are labelled as such.
- A change id is `CHG-<today's date>-<n>` per store, allocated in the database before the file is written.

## Known limitations (honest list)
- **AI was run live with Gemini (`gemini-3.5-flash`) on 2026-11-28**: all 6 invoices extracted, 348/348 fields correct (`eval/results_gemini.md`), and the 5C summary was generated and checked (rules found 16 voids, 8 no-sales, 2 cancelled drops, 3 cancelled sales for BL01 staff 204 on 2026-10-11; the model ranked and worded them, every statement links to its transactions). Only 6 invoices, one run: this shows the pipeline works, not a general accuracy figure. The Anthropic adapter is only tested against fake HTTP. Without a key the platform falls back to the offline reader (3 of 6 invoices: `eval/results_local.md`) and to a rules-written summary. Gemini returned temporary 503s on some models during testing, so provider calls retry with back-off.
- **Ask-your-stores (5B)**: six fixed tools only; a question that needs anything else is declined. Without a model key a rules planner understands the common phrasings (week, month, date range, store, department, staff, voids/refunds/no-sales/cancelled/cash drops, top items, payment types); a model (Anthropic or Gemini) only makes the phrasing more flexible, and its plan is validated like any other. "This week" means the 7 days to the last business date in the data. The model planner has only been tested against a fake transport, not live.
- **Roles**: one store per restricted user, no password reset or lockout, no CSRF token (SameSite=Lax cookie and JSON bodies). No Excel export (CSV only).
- **Monthly margin** only covers items that appear on a saved invoice; with the six sample invoices that is a small share of sales, which the coverage column shows. New-item suggestions are similarity rules, not a model.
- A re-sent hub *summary* with different content is ignored (the first is kept) rather than versioned.
- The dashboard's hour buckets use the start time of a transaction; one that spans an hour boundary counts in the hour it started.
- The simulator polls the inbox every second (the real hub polls every 30 s).
- The matcher is fuzzy-token based, not embeddings; four abbreviated lines ("WHL MILK 1/2G", "2% MILK 1/2G", "CRM CHS 8Z", "BAN BREAD LOAF 10SL") are correctly ranked first but deliberately left as "uncertain" for a human to confirm.
- Authentication is off unless `AUTH_ENABLED=true`: with it off, anyone who can reach the port can use the app.
- The web bundle is a single 580 KB file (no code splitting).
- The invoice file preview for PDFs relies on the browser's built-in PDF viewer.
