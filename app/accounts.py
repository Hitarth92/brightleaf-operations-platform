"""Business accounts. The hub accepts no account maintenance from software (error E410), so the platform only
READS charges that came from the hub and keeps its own payment ledger. Nothing here writes to the inbox."""
from __future__ import annotations
import calendar
from datetime import date, timedelta
from decimal import Decimal

from . import db

Z = Decimal("0.00")
CHARGES = """(SELECT DISTINCT ON (store_id, seq, account_id) store_id, seq, account_id, amount, business_date, source
              FROM account_charges ORDER BY store_id, seq, account_id, source DESC) ch"""   # a tender row wins over a summary-only row


def terms_days(terms: str | None) -> int:
    digits = "".join(x for x in (terms or "") if x.isdigit())
    return int(digits) if digits else 30


def list_accounts():
    with db.tx() as c:
        rows = c.execute(f"""SELECT COALESCE(a.account_id, ch.account_id) account_id, a.business_name, a.home_store, a.credit_limit, a.terms, a.status,
                             (a.account_id IS NOT NULL) is_known,
                             COALESCE(SUM(ch.amount),0) charges, COUNT(ch.seq) charge_count
                             FROM business_accounts a FULL JOIN {CHARGES} ON ch.account_id=a.account_id
                             GROUP BY 1,2,3,4,5,6,7 ORDER BY 1""").fetchall()
        paid = {r["account_id"]: r["p"] for r in c.execute("SELECT account_id, SUM(amount) p FROM account_payments GROUP BY 1")}
    for r in rows:
        r["payments"] = paid.get(r["account_id"], Z)
        r["balance"] = r["charges"] - r["payments"]
        r["over_limit"] = bool(r["credit_limit"] is not None and r["balance"] > r["credit_limit"])
        warn = []
        if not r["is_known"]: warn.append("Not in business_accounts.csv: unknown account, review required")
        if r["status"] and r["status"] != "ACTIVE": warn.append(f"Account is {r['status']} but has charges")
        if r["over_limit"]: warn.append("Balance is over the credit limit")
        r["warnings"] = warn
    return rows


def charges_for(account_id: str):
    with db.tx() as c:
        return c.execute(f"""SELECT ch.store_id, ch.seq, ch.business_date, ch.amount, ch.source,
                             EXISTS (SELECT 1 FROM tenders x WHERE x.store_id=ch.store_id AND x.seq=ch.seq) has_tender
                             FROM {CHARGES} WHERE ch.account_id=%s ORDER BY ch.business_date, ch.seq""", (account_id,)).fetchall()


def add_payment(account_id: str, paid_on: date, amount: Decimal, reference: str | None):
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM business_accounts WHERE account_id=%s", (account_id,)).fetchone():
            raise ValueError("unknown account: payments can only be recorded for accounts in the master list")
        return c.execute("INSERT INTO account_payments(account_id,paid_on,amount,reference) VALUES (%s,%s,%s,%s) RETURNING *", (account_id, paid_on, amount, reference)).fetchone()


def payments_for(account_id: str):
    with db.tx() as c:
        return c.execute("SELECT * FROM account_payments WHERE account_id=%s ORDER BY paid_on,id", (account_id,)).fetchall()


def statement(account_id: str, month: str) -> dict:
    y, m = (int(x) for x in month.split("-"))
    start, end = date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])
    with db.tx() as c:
        acct = c.execute("SELECT * FROM business_accounts WHERE account_id=%s", (account_id,)).fetchone()
        ch = c.execute(f"""SELECT ch.store_id, ch.seq, ch.business_date, ch.amount FROM {CHARGES} WHERE ch.account_id=%s ORDER BY ch.business_date, ch.seq""", (account_id,)).fetchall()
        pay = c.execute("SELECT paid_on, amount, reference FROM account_payments WHERE account_id=%s ORDER BY paid_on,id", (account_id,)).fetchall()
    if acct is None and not ch:
        raise KeyError(account_id)
    opening = sum((x["amount"] for x in ch if x["business_date"] < start), Z) - sum((x["amount"] for x in pay if x["paid_on"] < start), Z)
    mc = [x for x in ch if start <= x["business_date"] <= end]
    mp = [x for x in pay if start <= x["paid_on"] <= end]
    charges, payments = sum((x["amount"] for x in mc), Z), sum((x["amount"] for x in mp), Z)
    closing = opening + charges - payments
    terms = acct["terms"] if acct else None
    notes = []
    if acct is None: notes.append("This account is not in the master list (unknown account). Review before billing.")
    elif acct["status"] != "ACTIVE": notes.append(f"Account status is {acct['status']}.")
    if acct and acct["credit_limit"] is not None and closing > acct["credit_limit"]: notes.append(f"Closing balance {closing} exceeds the credit limit {acct['credit_limit']}.")
    if not pay: notes.append("No payments are recorded. The hub exports no payment data; payments are recorded in this platform only.")
    return {"account_id": account_id, "business_name": acct["business_name"] if acct else None, "month": month,
            "statement_date": end, "terms": terms, "due_date": end + timedelta(days=terms_days(terms)),
            "credit_limit": acct["credit_limit"] if acct else None, "opening_balance": opening, "total_charges": charges,
            "total_payments": payments, "closing_balance": closing, "charges": mc, "payments": mp, "notes": notes}


def statement_html(s: dict) -> str:
    rows = "".join(f"<tr><td>{c['business_date']}</td><td>{c['store_id']} #{c['seq']}</td><td>Charge</td><td class=r>{c['amount']}</td></tr>" for c in s["charges"])
    rows += "".join(f"<tr><td>{p['paid_on']}</td><td>{p['reference'] or ''}</td><td>Payment</td><td class=r>-{p['amount']}</td></tr>" for p in s["payments"])
    notes = "".join(f"<li>{n}</li>" for n in s["notes"])
    return f"""<!doctype html><meta charset=utf-8><title>Statement {s['account_id']} {s['month']}</title>
<style>body{{font:15px system-ui;max-width:720px;margin:2rem auto}}table{{width:100%;border-collapse:collapse}}td,th{{padding:.35rem;border-bottom:1px solid #ccc;text-align:left}}.r{{text-align:right}}</style>
<h1>Brightleaf Market: monthly statement</h1><p><b>{s['business_name'] or 'Unknown account'}</b> ({s['account_id']})<br>Month {s['month']} | statement date {s['statement_date']} | due {s['due_date']} ({s['terms'] or 'terms unknown'})</p>
<table><tr><th>Date</th><th>Reference</th><th>Type</th><th class=r>Amount</th></tr>{rows}</table>
<p>Opening balance {s['opening_balance']} | Charges {s['total_charges']} | Payments {s['total_payments']} | <b>Closing balance {s['closing_balance']}</b></p><ul>{notes}</ul>"""
