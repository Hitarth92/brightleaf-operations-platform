# AI design: why AI is needed at each step, and what happens when it is wrong

The rule everywhere: **a model reads or words things; code does every calculation and every check.** No total, unit cost, margin, count or link is produced by a model.

| Step | Why AI is needed here | What code does instead of trusting it | If the AI is wrong |
|---|---|---|---|
| **Read an invoice** (5A) | Six suppliers, six layouts, photos with skew and shadows, a scan with no text layer and a handwritten correction. Fixed templates cannot cope; reading is the job of a vision model. | Output must match a strict JSON schema (Pydantic). Numbers are copied as printed (strings) and parsed to `Decimal` in code. | Invalid output is retried once with the validation error; if it fails again the invoice goes to **manual entry** with the same checks. A wrong digit is caught by the arithmetic checks below. |
| **Check the invoice** (5A) | Not used. | `cases x case cost = line total`, lines = subtotal, subtotal + fees + signed discounts = total, deposit math, unit cost = case cost / units per case. | Nothing to be wrong: any difference is shown with the exact amount (Cascade total +10.00, Greenline handwritten 4 to 3) and **blocks saving** unless a person overrides, which is recorded. |
| **Match lines to the price list** (5A) | Descriptions are abbreviated ("CRM CHS 8Z", "WHL MILK 1/2G"). Exact string match fails, so similarity is needed. | Exact item code first; a printed code that is not in the price list is a **new item** and is never fuzzy-matched. Otherwise a deterministic scorer (abbreviation expansion, token overlap) gives a confidence and the top 3 candidates. | Below 80% or close to a second candidate the line is "uncertain" and the reviewer chooses from the candidates, picks any item, or marks it new. Measured: correct item ranked first on 17 of 17 retail lines, 13 of 13 auto-accepted correct. |
| **Margins and suggested prices** (5A) | Not used. | Margin = (price - unit cost) / price in `Decimal`; suggested price rounds up to end in 9; it goes through Module 4 as a **draft** the owner must send. | Not applicable. A bad suggestion is just a draft that is never sent. |
| **Detect unusual activity** (5C) | Not used: detection must be repeatable and explainable. | Rules with stated thresholds (voids, no-sale bursts, cancelled drops, orphan and double refunds, cash variance). Every finding lists its transactions. | Thresholds are visible and tunable. A false alarm is a finding a human dismisses. |
| **Rank, group and word the findings** (5C) | Turning 5 related findings about one person into two clear sentences, ordered by importance, is a language task. | The model only sees the findings. It may cite only existing finding ids; every number in its text must already appear in the cited findings; every high-priority finding must be covered; links to transactions come from the findings, not the model. | Any breach, a schema error, an API failure or no key: the **code-written text is used** and the reason is shown on screen. |

## Failure handling summary
- No API key or no network: the platform keeps working. Invoices go to the offline reader (text PDFs) or manual entry; the loss-prevention summary is written by rules.
- Output is never trusted before validation. Every AI call has a schema, one retry with the error, and a deterministic fallback.
- Keys come only from environment variables (`.env.example`); nothing is committed.

## Evaluation
`python -m eval.run_eval --provider <local|anthropic|gemini>` runs extraction on all six provided invoices and reports field-level accuracy, whether the planted problems were caught by code, and matching quality. Results: `eval/results_local.md` (offline: 3 of 6 invoices readable, 100% of their fields) and `eval/results_fixture.md` (validators and matcher only, with ground truth fed in). A run with a vision provider needs a key that was not available.
