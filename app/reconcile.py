"""End-of-day reconciliation. All arithmetic is exact Decimal.

Rules (documented in docs/reconciliation-rules.md)
- Net sales = sum of non-void item lines on COMPLETED sales and refunds, before tax. Refund lines are negative.
- Voided lines are not sales. Cancelled transactions are not sales. Both are only counted as exceptions.
- The hub counts line voids only on completed transactions (a void inside a cancelled sale is not counted).
- Cancelled amount = gross (net + tax) of the cancelled sale. Refund amount = gross (negative).
- Tax = per transaction, per tax group, rounded half up (taken from the hub's own per-transaction Tax rows,
  which we verify with tax_for() at import time).
- Gift card load = money received, not a sale, not taxed. grand = net + tax + loads = sum of tenders.
- Cash drop count excludes cancelled drops (the hub reports those separately); cancelled drops carry 0.00.
- Expected cash = opening float + CASH tender amounts (already net of change, refunds negative) - completed cash drops.
"""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from datetime import date
from decimal import Decimal

from . import db

Z = Decimal("0.00")
MATCHED, MISMATCH, REVIEW = "Matched", "Mismatch", "Review required"
COMPLETED_PAIR = "t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND')"


@dataclass
class Row:
    section: str
    key: str
    computed: Decimal | None
    reported: Decimal | None
    status: str
    diff: Decimal | None = None
    explanation: str = ""
    refs: list[int] = field(default_factory=list)   # transaction seqs behind the explanation

    def to_dict(self):
        d = asdict(self)
        for k in ("computed", "reported", "diff"):
            d[k] = None if d[k] is None else str(d[k])
        return d


def _mk(section, key, computed, reported, review=False, explanation="", refs=None) -> Row:
    if reported is None or computed is None:
        return Row(section, key, computed, reported, REVIEW, None, explanation or "figure missing on one side", refs or [])
    diff = (reported - computed)
    if diff == 0:
        return Row(section, key, computed, reported, MATCHED, Z)
    return Row(section, key, computed, reported, REVIEW if review else MISMATCH, diff, explanation, refs or [])


def damaged_files(c, store, d):
    """Why this store-day may be incomplete. A damaged file only matters if transactions are actually missing
    (a gap in the store's sequence numbers): a damaged COPY of a file we already loaded loses nothing.
    A gap with no damaged file (a batch the hub never wrote) is reported too."""
    gaps = missing_seq(c, store, d)
    if not gaps:
        return []
    files = c.execute("""SELECT file_name,status,reason FROM import_files WHERE store_id=%s AND business_date=%s
                         AND file_kind='TLOG' AND status IN ('QUARANTINED','PARTIAL') AND rows_accepted + rows_rejected > 0
                         AND (rows_rejected > 0 OR rows_accepted > rows_duplicate)""", (store, d)).fetchall()
    return files or [{"file_name": "(missing transactions)", "status": "GAP", "reason": "sequence numbers missing: " + ", ".join(f"{a}-{b}" for a, b in gaps)}]


def missing_seq(c, store, d):
    """Sequence numbers absent between neighbouring transactions of this business day."""
    rows = c.execute("SELECT seq,business_date FROM transactions WHERE store_id=%s ORDER BY seq", (store,)).fetchall()
    out = []
    for a, b in zip(rows, rows[1:]):
        if b["seq"] - a["seq"] > 1 and (a["business_date"] == d or b["business_date"] == d):
            out.append((a["seq"] + 1, b["seq"] - 1))
    return out


def computed(c, store, d, shift=None) -> dict:
    sh = "AND t.shift_no=%s" if shift else ""
    args = (store, d) + ((shift,) if shift else ())
    base = f"FROM transactions t WHERE t.store_id=%s AND t.business_date=%s {sh}"
    out: dict = {}
    out["departments"] = {r["dept_code"]: (r["q"], r["a"]) for r in c.execute(f"""
        SELECT l.dept_code, SUM(l.qty) q, SUM(l.amount) a FROM transaction_lines l JOIN transactions t USING (store_id,seq)
        WHERE t.store_id=%s AND t.business_date=%s {sh} AND {COMPLETED_PAIR} AND NOT l.is_void GROUP BY 1""", args)}
    out["tenders"] = {r["tender_type"]: (r["n"], r["a"]) for r in c.execute(f"""
        SELECT x.tender_type, COUNT(*) n, SUM(x.amount) a FROM tenders x JOIN transactions t USING (store_id,seq)
        WHERE t.store_id=%s AND t.business_date=%s {sh} AND {COMPLETED_PAIR} GROUP BY 1""", args)}
    out["taxes"] = {r["tax_group"]: (r["tb"], r["tx"]) for r in c.execute(f"""
        SELECT x.tax_group, SUM(x.taxable) tb, SUM(x.tax) tx FROM transaction_taxes x JOIN transactions t USING (store_id,seq)
        WHERE t.store_id=%s AND t.business_date=%s {sh} AND {COMPLETED_PAIR} GROUP BY 1""", args)}
    g = c.execute(f"""SELECT COUNT(*) n, COALESCE(SUM(g.amount),0) a FROM gift_card_activity g JOIN transactions t USING (store_id,seq)
                      WHERE t.store_id=%s AND t.business_date=%s {sh} AND t.status='COMPLETED' AND g.action='LOAD'""", args).fetchone()
    out["gift"] = (g["n"], g["a"])
    tot = c.execute(f"""SELECT COUNT(*) n, COALESCE(SUM(net),0) net, COALESCE(SUM(tax),0) tax, COALESCE(SUM(gift_card_loads),0) gift,
                        COALESCE(SUM(grand_total),0) grand {base} AND {COMPLETED_PAIR}""", args).fetchone()
    out["totals"] = tot
    net = c.execute(f"""SELECT COALESCE(SUM(l.amount),0) a FROM transaction_lines l JOIN transactions t USING (store_id,seq)
                        WHERE t.store_id=%s AND t.business_date=%s {sh} AND {COMPLETED_PAIR} AND NOT l.is_void""", args).fetchone()["a"]
    out["net"] = net
    d_ = c.execute(f"""SELECT COUNT(*) n, COALESCE(SUM(cd.amount),0) a, COUNT(*) FILTER (WHERE cd.status='CANCELLED') cx, COUNT(*) FILTER (WHERE cd.status='OK') okn,
                       COALESCE(SUM(cd.amount) FILTER (WHERE cd.status='OK'),0) ok
                       FROM cash_drops cd JOIN transactions t USING (store_id,seq) WHERE t.store_id=%s AND t.business_date=%s {sh}""", args).fetchone()
    out["drops"] = d_
    out["exc"] = c.execute(f"""SELECT
        (SELECT COUNT(*) FROM transaction_lines l JOIN transactions t USING (store_id,seq) WHERE t.store_id=%s AND t.business_date=%s {sh} AND t.status='COMPLETED' AND l.is_void) lv,
        (SELECT COALESCE(SUM(l.amount),0) FROM transaction_lines l JOIN transactions t USING (store_id,seq) WHERE t.store_id=%s AND t.business_date=%s {sh} AND t.status='COMPLETED' AND l.is_void) lva,
        (SELECT COUNT(*) {base} AND t.status='CANCELLED' AND t.txn_type='SALE') cn,
        (SELECT COALESCE(SUM(grand_total),0) {base} AND t.status='CANCELLED' AND t.txn_type='SALE') cna,
        (SELECT COUNT(*) {base} AND t.status='COMPLETED' AND t.txn_type='REFUND') rf,
        (SELECT COALESCE(SUM(grand_total),0) {base} AND t.status='COMPLETED' AND t.txn_type='REFUND') rfa,
        (SELECT COUNT(*) {base} AND t.txn_type='NO_SALE') ns""", args * 7).fetchone()
    return out


def _explain_amount(c, store, d, dept, diff):
    """Look for a single voided line (or gift card load) whose amount equals the difference."""
    if diff > 0:
        r = c.execute("""SELECT l.seq,l.description,l.amount FROM transaction_lines l JOIN transactions t USING (store_id,seq)
                         WHERE t.store_id=%s AND t.business_date=%s AND t.status='COMPLETED' AND l.is_void AND l.amount=%s
                         AND (%s::text IS NULL OR l.dept_code=%s::text)""", (store, d, diff, dept, dept)).fetchall()
        if r:
            x = r[0]
            return (f"The hub appears to have counted a voided line as a sale: {x['description']} {x['amount']} (seq {x['seq']}). "
                    f"Voided lines are not sales.", [x["seq"]])
        g = c.execute("""SELECT g.seq,g.amount FROM gift_card_activity g JOIN transactions t USING (store_id,seq)
                         WHERE t.store_id=%s AND t.business_date=%s AND g.action='LOAD' AND g.amount=%s""", (store, d, diff)).fetchall()
        if g:
            return (f"A gift card load of {g[0]['amount']} (seq {g[0]['seq']}) was booked by the hub as a sale as well as a load. "
                    f"A gift card load is money received, not a sale, so net sales are overstated.", [g[0]["seq"]])
    return ("", [])


def reconcile_eod(store: str, d: date) -> dict:
    with db.tx() as c:
        s = c.execute("SELECT * FROM summaries WHERE kind='EOD' AND store_id=%s AND business_date=%s", (store, d)).fetchone()
        dmg = damaged_files(c, store, d)
        gaps = missing_seq(c, store, d)
        review_note = ""
        if dmg:
            review_note = "Transaction file(s) damaged or partial: " + ", ".join(f"{x['file_name']} ({x['status']})" for x in dmg)
            if gaps:
                n = sum(b - a + 1 for a, b in gaps)
                review_note += f". {n} transaction(s) missing (seq {', '.join(f'{a}-{b}' for a, b in gaps)})."
        rows: list[Row] = []
        if s is None:
            return {"store": store, "date": str(d), "status": REVIEW, "note": "no end-of-day summary received", "rows": [], "checks": [], "shifts": []}
        cm = computed(c, store, d)
        rv = bool(dmg)
        # departments
        rd = {r["dept_code"]: r for r in c.execute("SELECT * FROM summary_departments WHERE summary_id=%s", (s["id"],))}
        for code in sorted(set(rd) | set(cm["departments"]), key=lambda x: int(x)):
            comp = cm["departments"].get(code, (Decimal(0), Z))[1]
            rep = rd[code]["amount"] if code in rd else Z
            row = _mk("Department sales", code, comp, rep, rv)
            row.key = f"{code} {rd[code]['name'] if code in rd else ''}".strip()
            if row.status == MISMATCH and not rv:
                row.explanation, row.refs = _explain_amount(c, store, d, code, row.diff)
            if row.diff is not None and row.diff != 0 and code not in cm["departments"] and not row.explanation:
                row.explanation, row.refs = _explain_amount(c, store, d, None, row.diff)
                if code not in {r["code"] for r in c.execute("SELECT code FROM departments")}:
                    row.explanation = (row.explanation + " " if row.explanation else "") + f"Department {code} is not a valid department."
            rows.append(row)
            if code in rd and code in cm["departments"]:
                qd = rd[code]["qty"] - cm["departments"][code][0]
                if qd != 0:
                    rows.append(Row("Department quantity", row.key, cm["departments"][code][0], rd[code]["qty"], REVIEW if rv else MISMATCH, qd, "quantity differs"))
        # tenders
        rt = {r["tender_type"]: r for r in c.execute("SELECT * FROM summary_tenders WHERE summary_id=%s", (s["id"],))}
        for t in sorted(set(rt) | set(cm["tenders"])):
            comp = cm["tenders"].get(t, (0, Z))[1]
            rep = rt[t]["amount"] if t in rt else Z
            row = _mk("Tender", t, comp, rep, rv)
            if row.status == MISMATCH and t == "ACCOUNT":
                orphan = c.execute("""SELECT a.seq,a.amount FROM account_charges a JOIN transactions t USING (store_id,seq)
                                      WHERE a.store_id=%s AND a.business_date=%s AND a.source='SUMMARY'
                                      AND NOT EXISTS (SELECT 1 FROM tenders x WHERE x.store_id=a.store_id AND x.seq=a.seq)""", (store, d)).fetchall()
                if orphan:
                    row.explanation = (f"Account charge in the hub summary has no tender in the transaction (seq {orphan[0]['seq']}, {orphan[0]['amount']}): "
                                       f"a completed sale with no payment line.")
                    row.refs = [orphan[0]["seq"]]
            rows.append(row)
            if t in rt and t in cm["tenders"] and rt[t]["cnt"] != cm["tenders"][t][0]:
                rows.append(Row("Tender count", t, Decimal(cm["tenders"][t][0]), Decimal(rt[t]["cnt"]), REVIEW if rv else MISMATCH, Decimal(rt[t]["cnt"] - cm["tenders"][t][0])))
        # tax
        rx = {r["tax_group"]: r for r in c.execute("SELECT * FROM summary_taxes WHERE summary_id=%s", (s["id"],))}
        for g in sorted(set(rx) | set(cm["taxes"])):
            ct, cx = cm["taxes"].get(g, (Z, Z))
            rows.append(_mk("Tax taxable", g, ct, rx[g]["taxable"] if g in rx else Z, rv))
            rows.append(_mk("Tax amount", g, cx, rx[g]["tax"] if g in rx else Z, rv))
        # gift cards + totals
        rows.append(_mk("Gift card loads", "amount", cm["gift"][1], s["gift_card_loads"] if s["gift_card_loads"] is not None else None, rv))
        # summary stores load totals in the gift_card_loads column; the loadAmount lives in the Gift section
        tot = cm["totals"]
        rows.append(_mk("Totals", "transactions", Decimal(tot["n"]), Decimal(s["transactions"]), rv))
        net_row = _mk("Totals", "net sales", cm["net"], s["net_sales"], rv)
        if net_row.status == MISMATCH and not rv:
            net_row.explanation, net_row.refs = _explain_amount(c, store, d, None, net_row.diff)
        rows.append(net_row)
        rows.append(_mk("Totals", "tax", tot["tax"], s["tax"], rv))
        rows.append(_mk("Totals", "grand total", tot["grand"], s["grand_total"], rv))
        # exceptions
        e = cm["exc"]
        for lab, comp, rep in [("line voids", Decimal(e["lv"]), s["line_voids"]), ("line void amount", e["lva"], s["line_void_amount"]),
                               ("cancelled transactions", Decimal(e["cn"]), s["cancelled_txns"]), ("cancelled amount", e["cna"], s["cancelled_amount"]),
                               ("refunds", Decimal(e["rf"]), s["refunds"]), ("refund amount", e["rfa"], s["refund_amount"]),
                               ("no-sales", Decimal(e["ns"]), s["no_sales"]),
                               ("cash drops (completed)", Decimal(cm["drops"]["okn"]), s["drop_count"]), ("cash drop amount", cm["drops"]["a"], s["drop_amount"]),
                               ("cancelled drops", Decimal(cm["drops"]["cx"]), s["drops_cancelled"])]:
            rows.append(_mk("Exceptions", lab, comp, None if rep is None else Decimal(rep), rv))
        # internal consistency of the hub summary
        checks = []
        def chk(name, lhs, rhs, note):
            ok = lhs == rhs
            checks.append({"check": name, "left": str(lhs), "right": str(rhs), "diff": str(rhs - lhs), "ok": ok, "note": "" if ok else note})
        dsum = sum((r["amount"] for r in rd.values()), Z)
        tsum = sum((r["amount"] for r in rt.values()), Z)
        taxable = sum((r["taxable"] for r in rx.values()), Z)
        taxsum = sum((r["tax"] for r in rx.values()), Z)
        chk("departments add up to net sales", dsum, s["net_sales"], "department lines do not sum to the stated net sales")
        chk("taxable amounts add up to net sales", taxable, s["net_sales"], "taxable bases do not sum to the stated net sales")
        chk("tax lines add up to stated tax", taxsum, s["tax"], "tax by group does not sum to the stated tax")
        chk("net + tax + gift card loads = grand total", s["net_sales"] + s["tax"] + s["gift_card_loads"], s["grand_total"], "the hub's stated grand total is not the sum of its own parts")
        chk("tenders add up to grand total", tsum, s["grand_total"], "tenders do not sum to the stated grand total")
        for ck in checks:
            if not ck["ok"]:
                rows.append(Row("Hub summary consistency", ck["check"], Decimal(ck["left"]), Decimal(ck["right"]), MISMATCH if not rv else REVIEW,
                                Decimal(ck["diff"]), "The hub's own summary disagrees with itself: " + ck["note"]))
        # shifts
        shifts = reconcile_shifts(c, store, d, rv)
        worst = REVIEW if rv else (MISMATCH if any(r.status != MATCHED for r in rows) or any(sx["status"] != MATCHED for sx in shifts) else MATCHED)
        if any(sx["status"] == REVIEW for sx in shifts) and worst != MISMATCH:
            worst = REVIEW
        if rv:
            for r in rows:
                if r.status in (REVIEW, MISMATCH) and not r.explanation:
                    r.explanation = review_note
        return {"store": store, "date": str(d), "status": worst, "note": review_note,
                "rows": [r.to_dict() for r in rows], "checks": checks, "shifts": shifts}


def reconcile_shifts(c, store, d, review) -> list[dict]:
    out = []
    for s in c.execute("SELECT * FROM summaries WHERE kind='SHIFT' AND store_id=%s AND business_date=%s ORDER BY shift_no", (store, d)):
        cm = computed(c, store, d, s["shift_no"])
        cash_taken = cm["tenders"].get("CASH", (0, Z))[1]
        ok_drops = cm["drops"]["ok"]
        expected = s["opening_float"] + cash_taken - ok_drops
        counted = s["counted_cash"]
        diff = counted - expected
        row = {"shift": s["shift_no"], "opening_float": str(s["opening_float"]), "cash_taken": str(cash_taken), "cash_drops": str(ok_drops),
               "expected_cash": str(expected), "counted_cash": str(counted), "difference": str(diff), "explanation": "", "refs": []}
        if diff == 0:
            row["status"] = MATCHED
        elif review:
            row["status"] = REVIEW
            row["explanation"] = "Transaction data for this day is incomplete (damaged file), so expected cash is understated."
        else:
            row["status"] = MISMATCH
            who = c.execute("""SELECT staff_id,COUNT(*) n FROM transactions WHERE store_id=%s AND business_date=%s AND shift_no=%s AND device_id LIKE 'R%%' GROUP BY 1 ORDER BY 2 DESC""",
                            (store, d, s["shift_no"])).fetchall()
            ns = c.execute("SELECT seq FROM transactions WHERE store_id=%s AND business_date=%s AND shift_no=%s AND txn_type='NO_SALE' ORDER BY seq", (store, d, s["shift_no"])).fetchall()
            kind = "short" if diff < 0 else "over"
            row["explanation"] = (f"Counted cash is {abs(diff)} {kind} against expected. No counting rule explains it; cash drops, voids and refunds were already applied. "
                                  f"Registers used by staff {', '.join(x['staff_id'] for x in who) or 'n/a'}; {len(ns)} no-sale(s) in this shift.")
            row["refs"] = [x["seq"] for x in ns]
        # tender comparison for the shift
        rt = {r["tender_type"]: r["amount"] for r in c.execute("SELECT * FROM summary_tenders WHERE summary_id=%s", (s["id"],))}
        td = [{"tender": t, "computed": str(cm["tenders"].get(t, (0, Z))[1]), "reported": str(rt.get(t, Z))}
              for t in sorted(set(rt) | set(cm["tenders"])) if cm["tenders"].get(t, (0, Z))[1] != rt.get(t, Z)]
        row["tender_differences"] = td
        if td and row["status"] == MATCHED:
            row["status"] = REVIEW if review else MISMATCH
        out.append(row)
    return out


def status_calendar() -> list[dict]:
    """One line per store-day for the reconciliation overview."""
    with db.tx() as c:
        days = c.execute("SELECT DISTINCT store_id, business_date FROM summaries WHERE kind='EOD' ORDER BY 2,1").fetchall()
    res = []
    for r in days:
        x = reconcile_eod(r["store_id"], r["business_date"])
        res.append({"store": x["store"], "date": x["date"], "status": x["status"],
                    "mismatches": sum(1 for q in x["rows"] if q["status"] == MISMATCH),
                    "review": sum(1 for q in x["rows"] if q["status"] == REVIEW)})
    return res
