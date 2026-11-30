# Demo script (5 to 10 minutes)

Setup once: follow the README, then in three terminals from the project root:
```
.venv/bin/uvicorn app.main:app --port 8100            # platform + web app  -> http://localhost:8100
.venv/bin/python simulator/hub_sim.py run --reset --day-seconds 8      # hub: one business day per 8 seconds
```
(`--reset` clears the simulator's live outbox; run `python -m app.reset` first for an empty platform database.)

| # | Required demo point | What to do and say |
|---|---|---|
| 1 | Simulator emitting files, dashboard updating | Open **Dashboard** while the simulator runs. The "live" dot is green; the date list grows and the numbers and hourly chart update without a reload. Show the simulator terminal printing `EMIT ...`. |
| 2 | Same file re-emitted, damaged file | `python simulator/hub_sim.py reemit TLOG_BL01_000040.xml` then `damage TLOG_BL01_000040.xml`. Open **Imports**: the copy is `DUPLICATE_FILE` (22 duplicates, nothing loaded), the damaged file is `QUARANTINED` with the reason. The day's total is unchanged. |
| 3 | Platform stopped and restarted | Stop the platform (Ctrl+C or kill -9). Let the simulator run on. Start the platform again: it lists the outbox, imports everything it missed, no duplicates. `python scripts/restart_demo.py` does this automatically and prints PASS. |
| 4 | End-of-day reconciliation with a mismatch explained | **Reconciliation**, click `BL02 · 10-03`: net sales differ by +25.00 and the screen explains it (a gift card load booked as a sale, seq 500334, linked). Also show `BL01 · 10-06` (voided line counted by the hub) and `BL02 · 10-09` (cash short 20.00 with no counting rule to explain it). |
| 5 | Bulk price change, one rejected, fixed, re-sent | **Prices**: Snacks, +5%, "round up to end in 9", **Preview** (old and new prices), **Create draft**, **Send to hub**: status goes Pending then Applied. Then edit a draft item to a 30-character description, **Send anyway**: the hub rejects it (E315). Click **Fix & re-send rejected items**, shorten the description, send: Applied. `python scripts/demo_flow.py` runs the same loop in text. |
| 6 | Invoice extracted, corrected, saved, margins | **Invoices**, pick `CascadeBeverage_CBC-55190.pdf`. The check panel flags that the printed total is 10.00 higher than its parts. Correct the printed total to 333.60, **Re-check**, **Save as purchase**. Show the new-item flag for Ginger Beer, then **Show margins** and **Create price change draft**. With a vision key configured, repeat with `GreenlineSupply_GHS-30418.jpg` (handwritten 4 to 3 correction is flagged). |
| 7 | Loss-prevention summary (5C) | **Loss prevention**, `BL01 · 10-11`: the ranked findings for staff 204, each with evidence links that open the transactions. Mention that code detects and a model (when configured) only words it, and that every number it writes is checked. |

| bonus | Ask (5B), margins, export, new items | **Ask**: "Which staff member had the most voids in October?" (answer, result table and query are shown); "What is the weather?" is declined. **Margins** after saving an invoice. **Reconciliation** > Export CSV. On an invoice: **Suggest details for new items**. |

The recorded version of this script is `docs/demo/brightleaf_demo.mp4` (`cd web && node demo-video.mjs` re-records it on a throwaway stack).

Extra things worth showing if time allows: **Accounts** (read-only against the hub, E410, local payments, statement), **Imports** (every file with accepted / duplicate / flagged counts).
