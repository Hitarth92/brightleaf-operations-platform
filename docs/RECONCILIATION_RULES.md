# Reconciliation rules

All arithmetic uses exact decimals (`Decimal` in Python, `NUMERIC` in PostgreSQL). There is no floating point anywhere in the money path.
Implemented in `app/reconcile.py`; every rule below has an automated test.

| Topic | Rule |
|---|---|
| Net sales | Sum of item line amounts on COMPLETED sales and refunds, before tax. Refund lines are negative. |
| Voided lines | Kept in the database, **not** sales, not taxed, not in department totals or tenders. |
| Cancelled transactions | Abandoned before payment: lines but no tenders. Not sales. Counted only as an exception. The hub's `cancelledAmount` is gross (net + tax). |
| Line-void exception count | The hub counts voided lines **only on completed transactions**. A void inside a cancelled sale is not counted by the hub, so we do not count it either. |
| Refunds | Negative lines, tax and tender. Included in net sales, department quantity and amount, tax and tenders. The hub's `refundAmount` is gross (includes tax). |
| Tax | Per transaction and per tax group, rounded half up to the cent (T0 0%, T1 8.00%, T2 9.50%). The importer recomputes it for every transaction and flags a difference. Summed per day it equals the hub's tax. |
| Gift card loads | Money received that the store owes back. **Not a sale, not taxed.** `grand total = net + tax + gift card loads = sum of tenders`. A `GIFT` tender is an ordinary tender. |
| Cash drops | Cancelled drops carry 0.00 and are reported separately; the hub's "cash drops" count excludes them. |
| Expected cash | `opening float + CASH tender amounts (already net of change, refunds negative) - completed cash drops`, per shift, compared with the hub's `countedCash`. |
| Counter / self-checkout | By device prefix: `R*` registers, `K*` kiosks. An unknown register (R9) is counted but flagged. |

## Status of each line
- **Matched**: computed equals reported.
- **Mismatch**: shows the difference and, where it can be told, the cause: a voided line counted by the hub, a gift card load also booked as a department sale, a completed sale with no tender that the hub still lists as an account charge, or cash short with no counting rule to explain it.
- **Review required**: the store-day has missing data (a damaged file *with* a gap in the sequence numbers, or a batch the hub never wrote). A damaged copy of a file that was already loaded loses nothing and does not trigger it.

## The hub's own summary is checked too
Five internal checks per end-of-day summary: departments add up to net sales, taxable amounts add up to net sales, tax lines add up to stated tax,
net + tax + gift card loads = grand total, tenders add up to grand total.

## Findings that are not counting errors
- **BL02 2026-10-03**: the hub books a 25.00 gift card load (seq 500334) as a sale in a non-existent department 90. Net sales overstated by 25.00, and the hub's grand total no longer equals net + tax + loads.
- **BL01 2026-10-04**: the hub's stated grand total is 10.00 above its own parts; every transaction agrees with the parts.
- **BL01 2026-10-06**: the hub counted a voided line (Honey 12oz, 6.49, seq 101215) as a sale.
- **BL02 2026-10-09 shift 2**: counted cash is 20.00 short of expected and no rule explains it. The only genuine cash variance in the data.
- **Behaviour**: BL01 staff 204 on 2026-10-11 (16 voids, 8 no-sales, 3 cancelled sales, 2 cancelled drops) with cash that balances, so it is a review item, not a proven loss. See the loss-prevention screen.
