"""Module 4: price list management and change files for the hub."""
from __future__ import annotations
import os
import re
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, ROUND_FLOOR, InvalidOperation
from pathlib import Path
from xml.sax.saxutils import quoteattr

from . import config, db
from .money import q2

MAX_PRICE = Decimal("999.99")
STORES = ("BL01", "BL02")


# ------------------------------------------------------------------ browsing
def list_items(store=None, q=None, dept=None, tax_group=None, age=None, active=None, limit=200, offset=0):
    where, args = ["1=1"], []
    def add(c, *v):
        where.append(c); args.extend(v)
    if store: add("i.store_id=%s", store)
    if q: add("(i.description ILIKE %s OR i.code LIKE %s)", f"%{q}%", f"{q}%")
    if dept: add("i.dept_code=%s", dept)
    if tax_group: add("i.tax_group=%s", tax_group)
    if age is not None: add("i.min_age>=%s", age) if age > 0 else add("i.min_age=0")
    if active is not None: add("i.active=%s", active)
    with db.tx() as c:
        rows = c.execute(f"""SELECT i.store_id,i.code,i.variant,i.description,i.dept_code,COALESCE(d.name,'?') dept_name,i.price,i.tax_group,i.min_age,i.unit,i.containers,i.active
                             FROM items i LEFT JOIN departments d ON d.code=i.dept_code WHERE {' AND '.join(where)}
                             ORDER BY i.dept_code::int, i.description, i.store_id, i.variant LIMIT %s OFFSET %s""", (*args, min(limit, 1000), offset)).fetchall()
        n = c.execute(f"SELECT COUNT(*) n FROM items i WHERE {' AND '.join(where)}", args).fetchone()["n"]
    return {"total": n, "rows": rows}


def departments():
    with db.tx() as c:
        return c.execute("SELECT code,name,default_tax_group,min_age FROM departments WHERE is_known ORDER BY code::int").fetchall()


# ---------------------------------------------------------- price arithmetic
def round_price(p: Decimal, mode: str) -> Decimal:
    """mode: 'cent' (nearest cent), 'end_in_9' (nearest price ending in 9 cents), 'end_in_9_up' (next price ending in 9, never lower), 'nickel' (nearest 0.05)."""
    if mode == "cent":
        return q2(p)
    if mode == "nickel":
        return (p / Decimal("0.05")).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * Decimal("0.05")
    if mode == "end_in_9":
        # candidates are x.x9 values: take the nearest, ties go up
        tenth = (p * 10).quantize(Decimal("1"), rounding=ROUND_FLOOR)           # floor to 0.1
        lo = tenth / 10 - Decimal("0.01")                                       # e.g. 2.79 for 2.8x
        hi = lo + Decimal("0.10")
        lo, hi = q2(lo), q2(hi)
        return hi if (hi - p) <= (p - lo) else lo
    if mode == "end_in_9_up":
        # smallest price ending in 9 cents that is not below the raw price (a "raise" never rounds down)
        tenth = (p * 10).quantize(Decimal("1"), rounding=ROUND_FLOOR)
        lo = q2(tenth / 10 - Decimal("0.01"))
        return lo if lo >= p else q2(lo + Decimal("0.10"))
    raise ValueError(f"unknown rounding mode {mode}")


def validate_item(it: dict, known_depts: set, known_tax: set, store_items: dict) -> list[dict]:
    """The hub's own rules (spec section 7.1), so problems are caught before sending."""
    errs = []
    def e(code, msg): errs.append({"code": code, "message": msg})
    a = it["action"]
    if not it.get("variant"): e("E312", "Variant is required. Send 000 for the base item.")
    if it.get("description") is not None and len(it["description"]) > 24: e("E315", "Description longer than 24 characters.")
    if it.get("new_price") is not None:
        p = Decimal(str(it["new_price"]))
        if not (Decimal("0") < p <= MAX_PRICE) or p != q2(p): e("E318", "Price must be > 0.00 and <= 999.99 with 2 decimals.")
    elif a in ("update",) and it.get("description") is None and it.get("dept_code") is None and it.get("tax_group") is None:
        e("E318", "Nothing to update: give a new price.")
    if it.get("dept_code") and it["dept_code"] not in known_depts: e("E320", "Department does not exist.")
    if it.get("tax_group") and it["tax_group"] not in known_tax: e("E321", "Tax group does not exist.")
    key = (it["code"], it.get("variant") or "")
    if a in ("update", "deactivate") and key not in store_items: e("E330", "Item not found.")
    if a == "add":
        if key in store_items: e("E331", "Item already exists.")
        for need, code in (("description", "E315"), ("new_price", "E318"), ("dept_code", "E320"), ("tax_group", "E321")):
            if not it.get(need): e(code, f"{need} is required for a new item.")
    return errs


def _store_ctx(c, store):
    items = {(r["code"], r["variant"]): r for r in c.execute("SELECT * FROM items WHERE store_id=%s", (store,))}
    depts = {r["code"] for r in c.execute("SELECT code FROM departments WHERE is_known")}
    tax = {r["code"] for r in c.execute("SELECT code FROM tax_groups")}
    return items, depts, tax


# ------------------------------------------------------------ drafts
def next_change_id(c, store: str, today: date | None = None) -> str:
    d = (today or date.today()).strftime("%Y%m%d")
    r = c.execute("SELECT COUNT(*)+1 n FROM change_requests WHERE store_id=%s AND change_id LIKE %s", (store, f"CHG-{d}-%")).fetchone()["n"]
    while c.execute("SELECT 1 FROM change_requests WHERE store_id=%s AND change_id=%s", (store, f"CHG-{d}-{r:04d}")).fetchone():
        r += 1
    return f"CHG-{d}-{r:04d}"


def preview_bulk(stores, dept=None, q=None, pct=None, delta=None, rounding="cent", tax_group=None) -> dict:
    """Old vs new prices for a bulk change. Nothing is saved."""
    if (pct is None) == (delta is None):
        raise ValueError("give exactly one of pct or delta")
    out = {}
    with db.tx() as c:
        for store in stores:
            where, args = ["store_id=%s", "active"], [store]
            if dept: where.append("dept_code=%s"); args.append(dept)
            if tax_group: where.append("tax_group=%s"); args.append(tax_group)
            if q: where.append("description ILIKE %s"); args.append(f"%{q}%")
            rows = c.execute(f"SELECT code,variant,description,price FROM items WHERE {' AND '.join(where)} ORDER BY description,variant", args).fetchall()
            items = []
            for r in rows:
                raw = r["price"] * (1 + Decimal(str(pct)) / 100) if pct is not None else r["price"] + Decimal(str(delta))
                new = round_price(raw, rounding)
                if new != r["price"]:
                    items.append({"action": "update", "code": r["code"], "variant": r["variant"], "description": r["description"],
                                  "old_price": r["price"], "new_price": new})
            out[store] = items
    return out


def _check_price_precision(v):
    """Prices are money: never round silently. 4.555 is an error, not 4.56."""
    if v is not None and Decimal(str(v)) != q2(Decimal(str(v))):
        raise ValueError(f"price {v} has more than 2 decimal places")


def create_draft(store: str, items: list[dict], note: str | None = None, supersedes_id: int | None = None) -> dict:
    """Validate and save a draft change request for one store. Returns the request with per-item validation."""
    for it in items:
        _check_price_precision(it.get("new_price"))
    with db.tx() as c:
        sx_items, depts, tax = _store_ctx(c, store)
        cid = next_change_id(c, store)
        req = c.execute("INSERT INTO change_requests(change_id,store_id,note,supersedes_id) VALUES (%s,%s,%s,%s) RETURNING id", (cid, store, note, supersedes_id)).fetchone()
        for it in items:
            cur = sx_items.get((it["code"], it.get("variant") or ""))
            c.execute("""INSERT INTO change_items(request_id,action,code,variant,old_price,new_price,description,old_description,dept_code,tax_group,min_age,unit,containers)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (req["id"], it["action"], it["code"], it.get("variant") or "", cur["price"] if cur else None, it.get("new_price"),
                       it.get("description"), cur["description"] if cur else None, it.get("dept_code"), it.get("tax_group"),
                       it.get("min_age"), it.get("unit"), it.get("containers")))
    return get_change(req["id"])


def get_change(rid: int) -> dict | None:
    with db.tx() as c:
        r = c.execute("SELECT * FROM change_requests WHERE id=%s", (rid,)).fetchone()
        if not r:
            return None
        items = c.execute("SELECT ci.*, i.description item_description FROM change_items ci LEFT JOIN items i ON i.store_id=%s AND i.code=ci.code AND i.variant=ci.variant WHERE request_id=%s ORDER BY ci.id", (r["store_id"], rid)).fetchall()
        sx_items, depts, tax = _store_ctx(c, r["store_id"])
        for it in items:
            it["issues"] = validate_item({"action": it["action"], "code": it["code"], "variant": it["variant"], "new_price": it["new_price"],
                                          "description": it["description"], "dept_code": it["dept_code"], "tax_group": it["tax_group"]}, depts, tax, sx_items) if r["status"] == "DRAFT" else []
        r["items"] = items
        r["valid"] = all(not i["issues"] for i in items) and bool(items)
        return r


def list_changes(store=None, status=None, limit=100):
    with db.tx() as c:
        rows = c.execute("""SELECT r.*, (SELECT COUNT(*) FROM change_items i WHERE i.request_id=r.id) item_count,
                            (SELECT COUNT(*) FROM change_items i WHERE i.request_id=r.id AND i.status='REJECTED') rejected_count
                            FROM change_requests r WHERE (%s::text IS NULL OR store_id=%s::text) AND (%s::text IS NULL OR status=%s::text)
                            ORDER BY r.id DESC LIMIT %s""", (store, store, status, status, limit)).fetchall()
    return rows


def edit_item(rid: int, item_id: int, fields: dict) -> dict:
    allowed = {"new_price", "description", "variant", "dept_code", "tax_group"}
    _check_price_precision(fields.get("new_price"))
    with db.tx() as c:
        st = c.execute("SELECT status FROM change_requests WHERE id=%s", (rid,)).fetchone()
        if not st or st["status"] != "DRAFT":
            raise ValueError("only a draft can be edited")
        for k, v in fields.items():
            if k in allowed:
                c.execute(f"UPDATE change_items SET {k}=%s WHERE id=%s AND request_id=%s", (v, item_id, rid))
    return get_change(rid)


def remove_item(rid: int, item_id: int) -> dict:
    with db.tx() as c:
        if c.execute("SELECT status FROM change_requests WHERE id=%s", (rid,)).fetchone()["status"] != "DRAFT":
            raise ValueError("only a draft can be edited")
        c.execute("DELETE FROM change_items WHERE id=%s AND request_id=%s", (item_id, rid))
    return get_change(rid)


# --------------------------------------------------------------- sending
def render_change_file(req: dict) -> str:
    L = ['<?xml version="1.0" encoding="UTF-8"?>',
         f'<ChangeFile changeId={quoteattr(req["change_id"])} storeId={quoteattr(req["store_id"])} created="{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}">',
         "  <Items>"]
    for i in req["items"]:
        a = f'action="{i["action"]}" code={quoteattr(i["code"])} variant={quoteattr(i["variant"])}'
        if i["new_price"] is not None: a += f' price="{i["new_price"]:.2f}"'
        if i["action"] == "add" or i["description"] is not None and i["action"] == "update" and i["description"] != i["old_description"]:
            if i["description"]: a += f' description={quoteattr(i["description"])}'
        if i["dept_code"]: a += f' dept={quoteattr(i["dept_code"])}'
        if i["tax_group"]: a += f' taxGroup={quoteattr(i["tax_group"])}'
        if i["action"] == "add":
            a += f' minAge="{i["min_age"] or 0}" unit={quoteattr(i["unit"] or "EA")} containers="{i["containers"] or 0}"'
        L.append(f"    <Item {a}/>")
    L += ["  </Items>", "</ChangeFile>", ""]
    return "\n".join(L)


def send_change(rid: int, force: bool = False, inbox: Path | None = None) -> dict:
    """Send a draft exactly once.

    1. Atomically claim the draft (DRAFT -> SENDING) in one UPDATE. A second click, a second process or a
       restart cannot claim it again.
    2. Write <name>.tmp and rename, so the hub never reads a half-written file. The file name is derived from
       the change id, so a retry after a crash overwrites the same file rather than adding another.
    3. Mark PENDING. If we crash between 2 and 3, recover_sending() finishes the job. As a last line of
       defence the hub itself ignores a change id it has already applied (ALREADY_APPLIED)."""
    inbox = Path(inbox or config.HUB_INBOX)
    req = get_change(rid)
    if not req:
        raise ValueError("unknown change")
    if req["status"] != "DRAFT":
        return {**req, "sent": False, "message": f"already {req['status']}; not sent again"}
    if not req["valid"] and not force:
        raise ValueError("draft has validation problems; fix them or send with force=true")
    with db.tx() as c:
        claimed = c.execute("UPDATE change_requests SET status='SENDING' WHERE id=%s AND status='DRAFT' RETURNING id", (rid,)).fetchone()
    if not claimed:
        return {**get_change(rid), "sent": False, "message": "claimed by another sender"}
    _write_and_mark(get_change(rid), inbox)
    return {**get_change(rid), "sent": True}


def _write_and_mark(req: dict, inbox: Path):
    inbox.mkdir(parents=True, exist_ok=True)
    name = f"CHG_{req['store_id']}_{req['change_id']}.xml"
    done = (inbox / "processed" / name).exists()
    if not done:
        tmp = inbox / (name + ".tmp")
        tmp.write_text(render_change_file(req), encoding="utf-8")
        os.replace(tmp, inbox / name)
    with db.tx() as c:
        c.execute("UPDATE change_requests SET status='PENDING', sent_at=COALESCE(sent_at, now()), file_name=%s WHERE id=%s AND status='SENDING'", (name, req["id"]))


def recover_sending(inbox: Path | None = None) -> int:
    """After a crash: finish changes stuck in SENDING (file may or may not have been written)."""
    inbox = Path(inbox or config.HUB_INBOX)
    with db.tx() as c:
        stuck = [r["id"] for r in c.execute("SELECT id FROM change_requests WHERE status='SENDING'")]
    for rid in stuck:
        _write_and_mark(get_change(rid), inbox)
    return len(stuck)


# ------------------------------------------------- results from the hub
def apply_hub_result(c, store: str, change_id: str, kind: str, result: str, error_code, message, items: list[dict]) -> None:
    """Called when an ACK / REJ is imported. Idempotent: replaying the same file changes nothing."""
    req = c.execute("SELECT * FROM change_requests WHERE store_id=%s AND change_id=%s", (store, change_id)).fetchone()
    if not req:
        return                        # a change we did not send (e.g. the sample ACKs); stored in hub_change_results only
    if result == "ALREADY_APPLIED":
        return                        # never downgrade or re-apply
    if kind == "REJ":
        c.execute("UPDATE change_requests SET status='REJECTED',resolved_at=now(),reason=%s WHERE id=%s", (f"{error_code}: {message}", req["id"]))
        c.execute("UPDATE change_items SET status='REJECTED',error_code=%s,message=%s WHERE request_id=%s", (error_code, message, req["id"]))
        return
    by = {(i["code"], i["variant"]): i for i in items}
    for ci in c.execute("SELECT * FROM change_items WHERE request_id=%s", (req["id"],)).fetchall():
        r = by.get((ci["code"], ci["variant"]))
        if r is None:
            continue
        if r["result"] == "APPLIED":
            c.execute("UPDATE change_items SET status='APPLIED',error_code=NULL,message=NULL WHERE id=%s", (ci["id"],))
            if not ci["applied_locally"]:
                _mirror_locally(c, req["store_id"], ci)
                c.execute("UPDATE change_items SET applied_locally=true WHERE id=%s", (ci["id"],))
        else:
            c.execute("UPDATE change_items SET status='REJECTED',error_code=%s,message=%s WHERE id=%s", (r.get("errorCode"), r.get("message"), ci["id"]))
    st = {r["status"] for r in c.execute("SELECT status FROM change_items WHERE request_id=%s", (req["id"],))}
    new = "APPLIED" if st == {"APPLIED"} else "REJECTED" if st == {"REJECTED"} else "PARTIAL" if "PENDING" not in st else "PENDING"
    c.execute("UPDATE change_requests SET status=%s,resolved_at=now() WHERE id=%s", (new, req["id"]))


def _mirror_locally(c, store, ci):
    """Keep our copy of the price list in step with what the hub confirmed."""
    if ci["action"] == "update":
        if ci["new_price"] is not None:
            c.execute("UPDATE items SET price=%s,updated_at=now() WHERE store_id=%s AND code=%s AND variant=%s", (ci["new_price"], store, ci["code"], ci["variant"]))
        if ci["description"]:
            c.execute("UPDATE items SET description=%s WHERE store_id=%s AND code=%s AND variant=%s", (ci["description"], store, ci["code"], ci["variant"]))
    elif ci["action"] == "deactivate":
        c.execute("UPDATE items SET active=false WHERE store_id=%s AND code=%s AND variant=%s", (store, ci["code"], ci["variant"]))
    elif ci["action"] == "add":
        c.execute("""INSERT INTO items(store_id,code,variant,description,dept_code,price,tax_group,min_age,unit,containers,active)
                     VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true) ON CONFLICT DO NOTHING""",
                  (store, ci["code"], ci["variant"], ci["description"], ci["dept_code"], ci["new_price"], ci["tax_group"], ci["min_age"] or 0, ci["unit"] or "EA", ci["containers"] or 0))


def resend_rejected(rid: int) -> dict:
    """New draft (new change id) holding only the rejected items, ready to be corrected and sent."""
    req = get_change(rid)
    if not req or req["status"] not in ("REJECTED", "PARTIAL"):
        raise ValueError("only a rejected or partly rejected change can be re-sent")
    rej = [i for i in req["items"] if i["status"] == "REJECTED"]
    items = [{"action": i["action"], "code": i["code"], "variant": i["variant"] or "000" if i["error_code"] == "E312" else i["variant"], "new_price": i["new_price"],
              "description": i["description"], "dept_code": i["dept_code"], "tax_group": i["tax_group"], "min_age": i["min_age"], "unit": i["unit"], "containers": i["containers"]} for i in rej]
    note = f"Re-send of {req['change_id']} (rejected items)"
    return create_draft(req["store_id"], items, note, supersedes_id=rid)
