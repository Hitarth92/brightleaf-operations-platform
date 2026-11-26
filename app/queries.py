"""Read-side queries for the dashboard and transaction screens. Money stays Decimal; the API serialises to strings."""
from __future__ import annotations
from datetime import date
from decimal import Decimal

from . import db, reconcile

COMPLETED_PAIR = "t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND')"


def stores():
    with db.tx() as c:
        return c.execute("SELECT store_id, name FROM stores ORDER BY store_id").fetchall()


def available_dates(store: str | None = None):
    with db.tx() as c:
        return [str(r["business_date"]) for r in c.execute(
            "SELECT DISTINCT business_date FROM transactions WHERE (%s::text IS NULL OR store_id=%s::text) ORDER BY 1", (store, store))]


def dashboard(store: str, d: date) -> dict:
    with db.tx() as c:
        a = (store, d)
        net = c.execute(f"""SELECT COALESCE(SUM(l.amount),0) total,
                COALESCE(SUM(l.amount) FILTER (WHERE t.channel='COUNTER'),0) counter,
                COALESCE(SUM(l.amount) FILTER (WHERE t.channel='SELF_CHECKOUT'),0) self_checkout,
                COALESCE(SUM(l.amount) FILTER (WHERE t.channel='UNKNOWN'),0) unknown_channel
                FROM transaction_lines l JOIN transactions t USING (store_id,seq)
                WHERE t.store_id=%s AND t.business_date=%s AND {COMPLETED_PAIR} AND NOT l.is_void""", a).fetchone()
        cnt = c.execute(f"""SELECT COUNT(*) FILTER (WHERE t.txn_type='SALE') sales, COUNT(*) FILTER (WHERE t.txn_type='REFUND') refunds, COUNT(*) txns
                FROM transactions t WHERE t.store_id=%s AND t.business_date=%s AND {COMPLETED_PAIR}""", a).fetchone()
        gift = c.execute("""SELECT COALESCE(SUM(g.amount),0) amt, COUNT(*) n FROM gift_card_activity g JOIN transactions t USING (store_id,seq)
                WHERE t.store_id=%s AND t.business_date=%s AND t.status='COMPLETED' AND g.action='LOAD'""", a).fetchone()
        hours = c.execute(f"""SELECT EXTRACT(HOUR FROM t.started_local)::int h, SUM(l.amount) net, COUNT(DISTINCT t.seq) n
                FROM transaction_lines l JOIN transactions t USING (store_id,seq)
                WHERE t.store_id=%s AND t.business_date=%s AND {COMPLETED_PAIR} AND NOT l.is_void GROUP BY 1 ORDER BY 1""", a).fetchall()
        tenders = c.execute(f"""SELECT x.tender_type, COUNT(*) n, SUM(x.amount) amount FROM tenders x JOIN transactions t USING (store_id,seq)
                WHERE t.store_id=%s AND t.business_date=%s AND {COMPLETED_PAIR} GROUP BY 1 ORDER BY 3 DESC""", a).fetchall()
        depts = c.execute(f"""SELECT l.dept_code, COALESCE(d.name, 'Unknown department') name, SUM(l.qty) qty, SUM(l.amount) amount, COALESCE(d.is_known,false) is_known
                FROM transaction_lines l JOIN transactions t USING (store_id,seq) LEFT JOIN departments d ON d.code=l.dept_code
                WHERE t.store_id=%s AND t.business_date=%s AND {COMPLETED_PAIR} AND NOT l.is_void GROUP BY 1,2,5 ORDER BY l.dept_code::int""", a).fetchall()
        watch = c.execute("""SELECT e.event_type, e.seq, e.line_no, e.occurred_local, e.device_id, e.staff_id, COALESCE(s.name,'?') staff_name, e.amount, e.detail
                FROM events e LEFT JOIN staff s ON s.store_id=e.store_id AND s.staff_id=e.staff_id
                WHERE e.store_id=%s AND e.business_date=%s ORDER BY e.occurred_local DESC, e.seq DESC LIMIT 300""", a).fetchall()
        notes = reconcile.damaged_files(c, store, d)
        flagged = c.execute("SELECT COUNT(DISTINCT txn_seq) n FROM import_flags WHERE store_id=%s AND txn_seq IN (SELECT seq FROM transactions WHERE store_id=%s AND business_date=%s)", (store, store, d)).fetchone()["n"]
        last = c.execute("SELECT MAX(id) m FROM import_files").fetchone()["m"]
    sales = cnt["sales"]
    return {
        "store": store, "date": str(d), "last_import_id": last,
        "headline": {"total_sales": net["total"], "counter_sales": net["counter"], "self_checkout_sales": net["self_checkout"],
                     "transactions": cnt["txns"], "sales_count": sales, "refund_count": cnt["refunds"],
                     "average_basket": (net["total"] / sales).quantize(Decimal("0.01")) if sales else Decimal("0.00"),
                     "gift_card_loads": gift["amt"], "gift_card_load_count": gift["n"], "unknown_channel_sales": net["unknown_channel"]},
        "hourly": hours, "tenders": tenders, "departments": depts, "watch": watch,
        "data_quality": {"incomplete_files": notes, "flagged_transactions": flagged},
    }


def search_transactions(store=None, date_from=None, date_to=None, dept=None, tender=None, event_type=None, q=None, status=None, limit=100, offset=0):
    where, args = ["1=1"], []
    def add(cond, *v):
        where.append(cond); args.extend(v)
    if store: add("t.store_id=%s", store)
    if date_from: add("t.business_date>=%s", date_from)
    if date_to: add("t.business_date<=%s", date_to)
    if status: add("t.status=%s", status)
    if dept: add("EXISTS (SELECT 1 FROM transaction_lines l WHERE l.store_id=t.store_id AND l.seq=t.seq AND l.dept_code=%s)", dept)
    if tender: add("EXISTS (SELECT 1 FROM tenders x WHERE x.store_id=t.store_id AND x.seq=t.seq AND x.tender_type=%s)", tender.upper())
    if event_type: add("EXISTS (SELECT 1 FROM events e WHERE e.store_id=t.store_id AND e.seq=t.seq AND e.event_type=%s)", event_type.upper())
    if q:
        add("""(t.seq::text=%s OR t.staff_id=%s OR t.device_id=%s OR EXISTS (SELECT 1 FROM transaction_lines l WHERE l.store_id=t.store_id AND l.seq=t.seq
                AND (l.description ILIKE %s OR l.item_code=%s)))""", q, q, q.upper(), f"%{q}%", q)
    sql = f"""SELECT t.store_id,t.seq,t.business_date,t.txn_type,t.status,t.device_id,t.staff_id,t.started_local,t.net,t.tax,t.grand_total,t.is_flagged,
              (SELECT string_agg(DISTINCT x.tender_type, ',') FROM tenders x WHERE x.store_id=t.store_id AND x.seq=t.seq) tenders
              FROM transactions t WHERE {' AND '.join(where)} ORDER BY t.business_date DESC, t.started_local DESC, t.seq DESC LIMIT %s OFFSET %s"""
    with db.tx() as c:
        rows = c.execute(sql, (*args, min(limit, 500), offset)).fetchall()
        total = c.execute(f"SELECT COUNT(*) n FROM transactions t WHERE {' AND '.join(where)}", args).fetchone()["n"]
    return {"total": total, "rows": rows}


def transaction_detail(store: str, seq: int):
    with db.tx() as c:
        t = c.execute("""SELECT t.*, s.name staff_name FROM transactions t LEFT JOIN staff s ON s.store_id=t.store_id AND s.staff_id=t.staff_id
                         WHERE t.store_id=%s AND t.seq=%s""", (store, seq)).fetchone()
        if not t:
            return None
        return {"transaction": t,
                "lines": c.execute("SELECT * FROM transaction_lines WHERE store_id=%s AND seq=%s ORDER BY line_no", (store, seq)).fetchall(),
                "taxes": c.execute("SELECT * FROM transaction_taxes WHERE store_id=%s AND seq=%s", (store, seq)).fetchall(),
                "tenders": c.execute("SELECT * FROM tenders WHERE store_id=%s AND seq=%s ORDER BY tender_no", (store, seq)).fetchall(),
                "gift_cards": c.execute("SELECT * FROM gift_card_activity WHERE store_id=%s AND seq=%s", (store, seq)).fetchall(),
                "cash_drop": c.execute("SELECT * FROM cash_drops WHERE store_id=%s AND seq=%s", (store, seq)).fetchone(),
                "events": c.execute("SELECT event_type,line_no,amount,detail FROM events WHERE store_id=%s AND seq=%s", (store, seq)).fetchall(),
                "flags": c.execute("SELECT kind,severity,detail FROM import_flags WHERE store_id=%s AND txn_seq=%s", (store, seq)).fetchall()}
