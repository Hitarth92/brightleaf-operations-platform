# Maintaining Brightleaf

## Layout (where things live)
| Folder / file | Responsibility | Rule of thumb |
|---|---|---|
| `app/main.py` | start-up, middleware, includes the routers, serves the built web app | no endpoints here |
| `app/routes/*.py` | HTTP only: parse the request, check access, call a service module, return `J(...)` | no SQL and no business rules here |
| `app/parsers/` | file formats (v2 XML, v3 JSON) into the common model in `app/model.py` | a new hub format = a new parser plus one line in `registry.py` |
| `app/importer.py`, `watcher.py` | exactly-once import, quarantine, flags | never touch files in the outbox |
| `app/reconcile.py`, `lossprev.py`, `margins.py`, `queries.py`, `exports.py` | read-side logic, all exact `Decimal` | money is never a float |
| `app/prices.py`, `accounts.py`, `invoices.py`, `ask.py`, `auth.py` | the other modules | each has its own tests |
| `app/ai/` | model providers, schemas, matching, validation | the model reads and words; code calculates |
| `migrations/` | SQL, applied in file-name order at start-up | add a new numbered file; never edit an applied one |
| `simulator/` | the hub simulator | standard library only, shares no code with `app/` |
| `tests/`, `web/e2e/` | backend tests (own DB schema) and browser tests (own stack) | run both before a release |

## Everyday tasks
- **New endpoint:** add the logic to a service module, a thin function in the matching `app/routes/` file, a role in `auth.required_role` if it is not a plain read, a test. `docs/openapi.json` is regenerated with `python -c "import json; from app.main import app; json.dump(app.openapi(), open('docs/openapi.json','w'), indent=1)"`.
- **New question type for "Ask":** add a pydantic parameter model, a function with fixed parameterised SQL, an entry in `ask.TOOLS`, a sentence in `write_answer`, and a test that compares the result with an independent query.
- **New reconciliation rule:** add it in `reconcile.py` and document it in `docs/RECONCILIATION_RULES.md`.
- **Schema change:** new `migrations/00N_*.sql`, then `python scripts/make_er_diagram.py` and re-export the PNG.

## Conventions
- Anything from a file or a model is untrusted: validate, flag, never crash the loop.
- Idempotency first: a second delivery of anything must change nothing.
- One database transaction per unit of work (`db.tx()`).
- Login is enforced in `auth.middleware`; endpoints that learn the store only from a body or a record call `auth.require_store`.

## Known maintenance debt (honest list)
- `reconcile.reconcile_eod` (about 100 lines) and `lossprev.detect` (about 125) are long. They are covered by tests that compare against independent calculations, so split them only together with those tests.
- The importer inserts row by row (about 0.3 s per file): fine at real hub rates, not for bulk loads.
- The web app is one 580 KB bundle and the screens are dense; split them when a screen is next changed.
- No linter is configured in the repository. An ad-hoc unused-import check and `tsc --noUnusedLocals` come out clean today (`ruff` was not run); adding a linter to CI would keep it so.
