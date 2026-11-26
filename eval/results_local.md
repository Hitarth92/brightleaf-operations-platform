# Invoice extraction evaluation: provider `local`

- Invoices extracted: **3/6**
- Field-level accuracy over ALL expected fields (unextracted invoices count as wrong): **180/348 (51.7%)**

| Field | Correct |
|---|---|
| date | 3/6 |
| invoice_no | 3/6 |
| line.case_cost | 28/54 |
| line.cases | 28/54 |
| line.description | 28/54 |
| line.item_code | 28/54 |
| line.line_total | 28/54 |
| line.units_per_case | 28/54 |
| printed_total | 3/6 |
| supplier | 3/6 |

## Planted problems caught by code (not by the model)
- CascadeBeverage_CBC-55190.pdf: caught
- GreenlineSupply_GHS-30418.jpg: NOT extracted

## Matching (lines without a printed code, from the extracted invoices)
- correct item ranked first: 0
- auto-accepted: 0 (correct: 0)
- new items flagged: 6/6

## Not extracted
- GreenlineSupply_GHS-30418.jpg: photo: needs a vision model (set AI_PROVIDER=anthropic or gemini)
- SunriseBakery_SBW-1029.pdf: scanned PDF without a text layer: needs a vision model
- ValleyFreshDairy_VFD-7741.jpg: photo: needs a vision model (set AI_PROVIDER=anthropic or gemini)

## Per invoice
- CascadeBeverage_CBC-55190.pdf: 64/64 fields, line count ok, validation errors ['INVOICE_TOTAL']
- GreenlineSupply_GHS-30418.jpg: not extracted (photo: needs a vision model (set AI_PROVIDER=anthropic or gemini))
- HarborCoffee_HCR-24117.pdf: 40/40 fields, line count ok, validation errors []
- PacificSnack_PSD-883201.pdf: 76/76 fields, line count ok, validation errors []
- SunriseBakery_SBW-1029.pdf: not extracted (scanned PDF without a text layer: needs a vision model)
- ValleyFreshDairy_VFD-7741.jpg: not extracted (photo: needs a vision model (set AI_PROVIDER=anthropic or gemini))
