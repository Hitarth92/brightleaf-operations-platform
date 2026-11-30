"""Monthly gross margin by department, using the unit costs from saved supplier invoices (module 5A).

Cost of goods sold = quantity sold x the unit cost on the most recent saved invoice for that item and store on or before the
sale date (falling back to the earliest later invoice when none came before). Only items that have a cost can be costed, so every
row reports how much of the department's sales that covers: margin is only meaningful where coverage is high. Items without a
cost are never guessed. All arithmetic is exact decimal."""
from __future__ import annotations
from decimal import Decimal

from . import db

Z = Decimal("0.00")
SQL = """
WITH costs AS (
  SELECT p.store_id, pl.item_code, pl.variant, p.invoice_date, p.id, pl.unit_cost
  FROM purchase_lines pl JOIN purchases p ON p.id = pl.purchase_id
  WHERE pl.item_code IS NOT NULL AND pl.unit_cost IS NOT NULL
), sold AS (
  SELECT t.store_id, l.dept_code, l.item_code, COALESCE(l.variant,'000') variant, t.business_date, l.qty, l.amount
  FROM transaction_lines l JOIN transactions t USING (store_id, seq)
  WHERE t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND') AND NOT l.is_void
    AND t.business_date >= %(first)s AND t.business_date < %(next)s AND (%(store)s::text IS NULL OR t.store_id = %(store)s::text)
), priced AS (
  SELECT s.*, (SELECT c.unit_cost FROM costs c WHERE c.store_id=s.store_id AND c.item_code=s.item_code AND c.variant=s.variant
               ORDER BY (c.invoice_date > s.business_date), ABS(c.invoice_date - s.business_date), c.id DESC LIMIT 1) unit_cost
  FROM sold s
)
SELECT p.dept_code, COALESCE(d.name,'Unknown department') dept_name,
       SUM(p.amount) sales,
       COALESCE(SUM(p.amount) FILTER (WHERE p.unit_cost IS NOT NULL),0) costed_sales,
       COALESCE(SUM(p.qty * p.unit_cost) FILTER (WHERE p.unit_cost IS NOT NULL),0) cogs
FROM priced p LEFT JOIN departments d ON d.code = p.dept_code
GROUP BY 1,2 ORDER BY p.dept_code::int"""


def monthly(month: str, store: str | None = None) -> dict:
    try:
        y, m = (int(x) for x in month.split("-"))
        first = f"{y:04d}-{m:02d}-01"
        nxt = f"{y + (m == 12):04d}-{(m % 12) + 1:02d}-01"
    except Exception:  # noqa: BLE001
        raise ValueError("month must look like 2026-10")
    if not 1 <= m <= 12:
        raise ValueError("month must look like 2026-10")
    with db.tx() as c:
        rows = c.execute(SQL, {"first": first, "next": nxt, "store": store}).fetchall()
        n_inv = c.execute("SELECT COUNT(*) n FROM purchases").fetchone()["n"]
    out = []
    for r in rows:
        sales, cs, cogs = r["sales"], r["costed_sales"], Decimal(r["cogs"]).quantize(Decimal("0.01"))
        gm = cs - cogs
        out.append({"dept_code": r["dept_code"], "dept_name": r["dept_name"], "sales": sales, "costed_sales": cs, "cogs": cogs,
                    "gross_margin": gm, "margin_pct": (gm / cs * 100).quantize(Decimal("0.1")) if cs else None,
                    "coverage_pct": (cs / sales * 100).quantize(Decimal("0.1")) if sales else None})
    tot_sales = sum((r["sales"] for r in out), Z)
    tot_cs = sum((r["costed_sales"] for r in out), Z)
    tot_cogs = sum((r["cogs"] for r in out), Z)
    return {"month": month, "store": store, "purchases_saved": n_inv, "departments": out,
            "total": {"sales": tot_sales, "costed_sales": tot_cs, "cogs": tot_cogs, "gross_margin": tot_cs - tot_cogs,
                      "margin_pct": ((tot_cs - tot_cogs) / tot_cs * 100).quantize(Decimal("0.1")) if tot_cs else None,
                      "coverage_pct": (tot_cs / tot_sales * 100).quantize(Decimal("0.1")) if tot_sales else None},
            "note": "Margin is computed only on items that have an invoice cost (the 'costed sales' column); coverage shows how much of the department that is."}
