"""CSV export of the end-of-day summary and reconciliation. Money is written as exact decimal text (never a float)."""
from __future__ import annotations
import csv
import io
from datetime import date

from . import db, reconcile


def safe(v) -> str:
    """Spreadsheet formula injection guard: a cell that starts with = + - @ is read as a formula by Excel; prefix it.
    Plain negative numbers are legitimate figures, so only non-numeric text is prefixed."""
    s = "" if v is None else str(v)
    if s and s[0] in "=+-@\t\r":
        try:
            float(s)
            return s
        except ValueError:
            return "'" + s
    return s


def eod_reconciliation_csv(store: str, d: date) -> str:
    rec = reconcile.reconcile_eod(store, d)
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(["Brightleaf Market end-of-day reconciliation", store, str(d), rec["status"]])
    if rec.get("note"):
        w.writerow(["Note", safe(rec["note"])])
    with db.tx() as c:
        s = c.execute("SELECT * FROM summaries WHERE kind='EOD' AND store_id=%s AND business_date=%s", (store, d)).fetchone()
    w.writerow([])
    w.writerow(["HUB END-OF-DAY SUMMARY (as reported)"])
    if s:
        for label, key in [("Transactions", "transactions"), ("Net sales", "net_sales"), ("Tax", "tax"), ("Gift card loads", "gift_card_loads"), ("Grand total", "grand_total"),
                           ("Line voids", "line_voids"), ("Cancelled transactions", "cancelled_txns"), ("Refunds", "refunds"), ("No-sales", "no_sales"),
                           ("Cash drops", "drop_count"), ("Cash drop amount", "drop_amount")]:
            w.writerow([label, s[key]])
    else:
        w.writerow(["no end-of-day summary received"])
    w.writerow([])
    w.writerow(["RECONCILIATION: computed from transactions vs hub summary"])
    w.writerow(["Section", "Line", "Computed", "Hub reported", "Difference", "Status", "Explanation", "Transactions"])
    for r in rec["rows"]:
        w.writerow([safe(r["section"]), safe(r["key"]), r["computed"], r["reported"], r["diff"], r["status"], safe(r["explanation"]), " ".join(map(str, r["refs"]))])
    w.writerow([])
    w.writerow(["HUB SUMMARY CONSISTENCY"])
    w.writerow(["Check", "Left", "Right", "Difference", "OK"])
    for ck in rec["checks"]:
        w.writerow([safe(ck["check"]), ck["left"], ck["right"], ck["diff"], "yes" if ck["ok"] else "no"])
    w.writerow([])
    w.writerow(["CASH BY SHIFT"])
    w.writerow(["Shift", "Opening float", "Cash taken", "Cash drops", "Expected cash", "Counted cash", "Difference", "Status", "Explanation"])
    for sh in rec["shifts"]:
        w.writerow([sh["shift"], sh["opening_float"], sh["cash_taken"], sh["cash_drops"], sh["expected_cash"], sh["counted_cash"], sh["difference"], sh["status"], safe(sh["explanation"])])
    return out.getvalue()
