# Invoice extraction evaluation: provider `fixture`

- Invoices extracted: **6/6**
- Field-level accuracy over ALL expected fields (unextracted invoices count as wrong): **348/348 (100.0%)**

> The fixture provider feeds the ground truth in. This run checks the validators and matcher, NOT extraction accuracy.

| Field | Correct |
|---|---|
| date | 6/6 |
| invoice_no | 6/6 |
| line.case_cost | 54/54 |
| line.cases | 54/54 |
| line.description | 54/54 |
| line.item_code | 54/54 |
| line.line_total | 54/54 |
| line.units_per_case | 54/54 |
| printed_total | 6/6 |
| supplier | 6/6 |

## Planted problems caught by code (not by the model)
- CascadeBeverage_CBC-55190.pdf: caught
- GreenlineSupply_GHS-30418.jpg: caught

## Matching (lines without a printed code, from the extracted invoices)
- correct item ranked first: 17
- auto-accepted: 13 (correct: 13)
- new items flagged: 6/6

## Not extracted
- none

## Per invoice
- CascadeBeverage_CBC-55190.pdf: 64/64 fields, line count ok, validation errors ['INVOICE_TOTAL']
- GreenlineSupply_GHS-30418.jpg: 58/58 fields, line count ok, validation errors ['LINE_TOTAL']
- HarborCoffee_HCR-24117.pdf: 40/40 fields, line count ok, validation errors []
- PacificSnack_PSD-883201.pdf: 76/76 fields, line count ok, validation errors []
- SunriseBakery_SBW-1029.pdf: 58/58 fields, line count ok, validation errors []
- ValleyFreshDairy_VFD-7741.jpg: 52/52 fields, line count ok, validation errors []
