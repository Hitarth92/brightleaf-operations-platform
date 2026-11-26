"""Module 5C: daily loss-prevention summary.

Stage 1 (code): rules detect unusual activity and link every finding to its transactions.
Stage 2 (model, optional): ranks, groups and explains the findings in plain language.
The model cannot add a finding, a transaction link or a number: ids are checked against stage 1 and every number
in its text must already appear in the findings' facts. If it breaks a rule, the code-written text is used instead.

Thresholds (calibrated on this data: a typical cashier-day has 1-4 voids, at most 2 no-sales, at most 1 cancelled sale):
  voids          >= 6 in a day (high if >= 3x the store's mean per cashier-day)
  no-sales       >= 3 within 60 minutes by one person (high), or >= 3 in a day (medium)
  cancelled sale >= 3 by one person in a day
  cash drop      cancelled and not redone in the shift (medium); >= 2 cancelled by one person in a day (high)
  refunds        original sale missing, or the same sale refunded twice (high); refunded to a different tender (low)
  cash           counted cash differs from expected (high from 10.00, else medium), except on days with missing data"""
from __future__ import annotations
import json
import re
from dataclasses import dataclass, field, asdict
from datetime import date, timedelta
from decimal import Decimal

from . import db, reconcile

VOID_MIN, NOSALE_BURST_N, NOSALE_BURST_MIN, NOSALE_DAY, CANCEL_MIN = 6, 3, 60, 3, 3
SEV_SCORE = {"high": 100, "medium": 50, "low": 15}


@dataclass
class Finding:
    id: str
    rule: str
    severity: str
    store_id: str
    business_date: str
    title: str
    detail: str
    facts: dict
    transactions: list = field(default_factory=list)     # [{seq, time, kind, detail}]
    staff_id: str | None = None
    staff_name: str | None = None
    score: int = 0


def _name(c, store, sid):
    r = c.execute("SELECT name FROM staff WHERE store_id=%s AND staff_id=%s", (store, sid)).fetchone()
    return r["name"] if r else f"staff {sid}"


def _who(sid, name):
    return "an unattended kiosk" if sid == "0" else f"{name} (staff {sid})"


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def hhmm(t):
    return t.strftime("%H:%M")


def detect(store: str, d: date) -> dict:
    F: list[Finding] = []
    with db.tx() as c:
        ev = c.execute("""SELECT e.*, t.shift_no FROM events e JOIN transactions t USING (store_id,seq) WHERE e.store_id=%s AND e.business_date=%s ORDER BY e.occurred_local, e.seq""", (store, d)).fetchall()
        base = c.execute("""SELECT AVG(n)::numeric(6,2) m FROM (SELECT COUNT(*) n FROM events WHERE store_id=%s AND event_type='VOID_LINE' AND staff_id<>'0' GROUP BY business_date,staff_id) x""", (store,)).fetchone()["m"] or Decimal("2")
        sales = {r["staff_id"]: r["n"] for r in c.execute("SELECT staff_id,COUNT(*) n FROM transactions WHERE store_id=%s AND business_date=%s AND txn_type='SALE' AND status='COMPLETED' GROUP BY 1", (store, d))}
        add = F.append

        def mk(rule, sev, sid, title, detail, facts, txns, key):
            nm = _name(c, store, sid) if sid else None
            add(Finding(f"{rule}:{store}:{d}:{key}", rule, sev, store, str(d), title, detail, facts, txns, sid, nm, SEV_SCORE[sev]))

        by = lambda t: [e for e in ev if e["event_type"] == t]
        tx = lambda e, kind: {"seq": e["seq"], "time": hhmm(e["occurred_local"]), "kind": kind, "detail": e["detail"] or ""}

        # --- voids
        groups = {}
        for e in by("VOID_LINE"):
            groups.setdefault(e["staff_id"], []).append(e)
        for sid, es in groups.items():
            if sid == "0" or len(es) < VOID_MIN:
                continue
            amt = sum((e["amount"] for e in es), Decimal(0))
            sev = "high" if len(es) >= 3 * base else "medium"
            nm = _name(c, store, sid)
            mk("VOID_CLUSTER", sev, sid, f"{len(es)} voided lines by {_who(sid, nm)}",
               f"{_cap(_who(sid, nm))} voided {len(es)} lines worth {amt} in one day; the store average is {base} per cashier-day. {sales.get(sid, 0)} completed sales that day.",
               {"voids": len(es), "amount": str(amt), "store_mean_per_cashier_day": str(base), "completed_sales": sales.get(sid, 0)}, [tx(e, "void") for e in es], sid)
        # --- no-sales
        ns_by = {}
        for e in by("NO_SALE"):
            ns_by.setdefault(e["staff_id"], []).append(e)
        for sid, es in ns_by.items():
            burst = None
            for i in range(len(es)):
                win = [x for x in es[i:] if (x["occurred_local"] - es[i]["occurred_local"]) <= timedelta(minutes=NOSALE_BURST_MIN)]
                if len(win) >= NOSALE_BURST_N and (burst is None or len(win) > len(burst)):
                    burst = win
            if burst or len(es) >= NOSALE_DAY:
                nm = _name(c, store, sid)
                sev = "high" if burst else "medium"
                extra = f" {len(burst)} of them within {NOSALE_BURST_MIN} minutes ({hhmm(burst[0]['occurred_local'])} to {hhmm(burst[-1]['occurred_local'])})." if burst else ""
                mk("NO_SALE_PATTERN", sev, sid, f"{len(es)} no-sales by {_who(sid, nm)}",
                   f"{_cap(_who(sid, nm))} opened the drawer {len(es)} times without a sale.{extra}",
                   {"no_sales": len(es), "in_burst": len(burst) if burst else 0, "burst_minutes": NOSALE_BURST_MIN}, [tx(e, "no-sale") for e in es], sid)
        # --- cancelled sales
        cn = {}
        for e in by("CANCELLED"):
            cn.setdefault(e["staff_id"], []).append(e)
        for sid, es in cn.items():
            if len(es) >= CANCEL_MIN and sid != "0":
                nm = _name(c, store, sid)
                amt = sum((e["amount"] for e in es), Decimal(0))
                mk("CANCELLED_SALES", "medium", sid, f"{len(es)} cancelled sales by {_who(sid, nm)}",
                   f"{_cap(_who(sid, nm))} abandoned {len(es)} sales worth {amt} before payment.", {"cancelled": len(es), "amount": str(amt)}, [tx(e, "cancelled sale") for e in es], sid)
        # --- cancelled cash drops
        drops = by("CASH_DROP")
        cxd = by("CASH_DROP_CANCELLED")
        per_staff = {}
        for e in cxd:
            per_staff.setdefault(e["staff_id"], []).append(e)
        for e in cxd:
            redone = any(x["shift_no"] == e["shift_no"] and x["device_id"] == e["device_id"] and x["occurred_local"] > e["occurred_local"] for x in drops)
            multi = len(per_staff[e["staff_id"]]) >= 2
            if not redone or multi:
                nm = _name(c, store, e["staff_id"])
                why = "no completed drop followed on that register in the shift" if not redone else "it was redone, but the same person cancelled more than one drop that day"
                mk("CANCELLED_DROP", "high" if multi else "medium", e["staff_id"], f"Cancelled cash drop by {_who(e['staff_id'], nm)} at {hhmm(e['occurred_local'])}",
                   f"A cash drop on {e['device_id']} at {hhmm(e['occurred_local'])} was cancelled; {why}.",
                   {"device": e["device_id"], "redone": redone, "cancelled_drops_by_staff_today": len(per_staff[e["staff_id"]])}, [tx(e, "cancelled drop")], f"{e['seq']}")
        # --- refunds (only the LATER refund of the same sale is the suspicious one)
        for e in by("REFUND"):
            t = c.execute("SELECT original_seq FROM transactions WHERE store_id=%s AND seq=%s", (store, e["seq"])).fetchone()
            orig = t["original_seq"]
            if orig is None:
                continue
            nm = _name(c, store, e["staff_id"])
            o = c.execute("SELECT seq,status,txn_type,business_date,staff_id FROM transactions WHERE store_id=%s AND seq=%s", (store, orig)).fetchone()
            if o is None:
                mk("REFUND_NO_SALE", "high", e["staff_id"], f"Refund {e['seq']} has no matching sale",
                   f"Refund {e['seq']} by {_who(e['staff_id'], nm)} at {hhmm(e['occurred_local'])} refers to sale {orig}, which does not exist.", {"refund_seq": e["seq"], "original_seq": orig, "amount": str(e["amount"])}, [tx(e, "refund")], str(e["seq"]))
                continue
            others = c.execute("SELECT seq,business_date FROM transactions WHERE store_id=%s AND txn_type='REFUND' AND original_seq=%s AND seq<%s ORDER BY seq", (store, orig, e["seq"])).fetchall()
            if others:
                o2 = others[0]
                mk("DOUBLE_REFUND", "high", e["staff_id"], f"Sale {orig} refunded more than once",
                   f"Sale {orig} was already refunded by transaction {o2['seq']}; refund {e['seq']} by {_who(e['staff_id'], nm)} refunds it again.",
                   {"original_seq": orig, "refund_seq": e["seq"], "other_refund_seq": o2["seq"], "amount": str(e["amount"])}, [tx(e, "refund"), {"seq": orig, "time": "", "kind": "original sale", "detail": ""}, {"seq": o2["seq"], "time": "", "kind": "earlier refund", "detail": ""}], str(e["seq"]))
            ot = {r["tender_type"] for r in c.execute("SELECT tender_type FROM tenders WHERE store_id=%s AND seq=%s", (store, orig))}
            rt = {r["tender_type"] for r in c.execute("SELECT tender_type FROM tenders WHERE store_id=%s AND seq=%s", (store, e["seq"]))}
            if ot and rt and not (ot & rt):
                mk("REFUND_TENDER_MISMATCH", "low", e["staff_id"], f"Refund {e['seq']} paid to a different tender than the sale",
                   f"Sale {orig} was paid by {', '.join(sorted(ot)).lower()}, but refund {e['seq']} was paid to {', '.join(sorted(rt)).lower()}.", {"refund_seq": e["seq"], "original_seq": orig}, [tx(e, "refund")], str(e["seq"]))
        # --- other flagged transactions of the day
        for r in c.execute("""SELECT f.kind,f.detail,t.seq,t.staff_id,t.started_local FROM import_flags f JOIN transactions t ON t.store_id=f.store_id AND t.seq=f.txn_seq
                              WHERE f.store_id=%s AND t.business_date=%s AND f.kind IN ('UNKNOWN_DEVICE','ACCOUNT_NOT_ACTIVE','UNKNOWN_ACCOUNT','NO_TENDER') ORDER BY t.seq""", (store, d)):
            title = {"UNKNOWN_DEVICE": "Sale on an unregistered register", "ACCOUNT_NOT_ACTIVE": "Charge to an inactive business account",
                     "UNKNOWN_ACCOUNT": "Charge to an unknown business account", "NO_TENDER": "Completed sale with no payment recorded"}[r["kind"]]
            mk(r["kind"], "medium", r["staff_id"], f"{title} (transaction {r['seq']})", f"{r['detail']} (staff {r['staff_id']}, {hhmm(r['started_local'])}).", {"seq": r["seq"]},
               [{"seq": r["seq"], "time": hhmm(r["started_local"]), "kind": "flagged", "detail": r["detail"]}], str(r["seq"]))
        # --- cash
        dmg = reconcile.damaged_files(c, store, d)
        shifts = reconcile.reconcile_shifts(c, store, d, bool(dmg))
        for s in shifts:
            diff = Decimal(s["difference"])
            if s["status"] == reconcile.MISMATCH and diff != 0:
                mk("CASH_VARIANCE", "high" if abs(diff) >= 10 else "medium", None, f"Shift {s['shift']} cash is {abs(diff)} {'short' if diff < 0 else 'over'}",
                   f"Counted cash {s['counted_cash']} against expected {s['expected_cash']} (float {s['opening_float']} + cash {s['cash_taken']} - drops {s['cash_drops']}).",
                   {"shift": s["shift"], "expected": s["expected_cash"], "counted": s["counted_cash"], "difference": s["difference"]},
                   [{"seq": q, "time": "", "kind": "no-sale in shift", "detail": ""} for q in s["refs"]], f"shift{s['shift']}")
        # one finding can come from several rules; keep ids unique
        seen, uniq = set(), []
        for f in F:
            if f.id not in seen:
                seen.add(f.id); uniq.append(f)
    # staff with several different findings that day are more concerning together
    cnt = {}
    for f in uniq:
        if f.staff_id and f.staff_id != "0":
            cnt[f.staff_id] = cnt.get(f.staff_id, 0) + 1
    for f in uniq:
        f.score += 10 * (cnt.get(f.staff_id, 1) - 1) if f.staff_id else 0
        f.score += min(20, len(f.transactions))
    uniq.sort(key=lambda f: -f.score)
    return {"findings": uniq, "incomplete": [{"file": x["file_name"], "reason": x["reason"]} for x in dmg]}


def clean_detail(f: Finding) -> str:
    return re.sub(r"\s+", " ", f.detail).strip()


def daily_summary(store: str, d: date, summarizer=None, refresh: bool = False) -> dict:
    from .ai import summarize as S
    if not refresh:
        with db.tx() as c:
            r = c.execute("""SELECT s.* FROM loss_summaries s WHERE s.store_id=%s AND s.business_date=%s AND NOT EXISTS
                             (SELECT 1 FROM import_files f WHERE f.store_id=s.store_id AND f.business_date=s.business_date AND f.imported_at > s.generated_at)""", (store, d)).fetchone()
        if r:                       # a file for this day that arrived after the summary makes it stale
            return {**r["payload"], "generated_by": r["generated_by"], "fallback_reason": r["fallback_reason"], "cached": True}
    det = detect(store, d)
    summ, by, why = S.summarize(det["findings"], summarizer if summarizer is not None else S.get_summarizer())
    payload = {"store": store, "date": str(d), **summ, "incomplete_data": det["incomplete"],
               "findings": [asdict(f) for f in det["findings"]]}
    with db.tx() as c:
        c.execute("""INSERT INTO loss_summaries(store_id,business_date,generated_by,fallback_reason,payload) VALUES (%s,%s,%s,%s,%s)
                     ON CONFLICT (store_id,business_date) DO UPDATE SET generated_by=EXCLUDED.generated_by,fallback_reason=EXCLUDED.fallback_reason,payload=EXCLUDED.payload,generated_at=now()""",
                  (store, d, by, why, json.dumps(payload, default=str)))
    return {**payload, "generated_by": by, "fallback_reason": why, "cached": False}
