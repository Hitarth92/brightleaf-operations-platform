"""Module 5A: supplier invoice capture.
Model extracts text -> code validates every number -> code matches to the price list -> human reviews -> save.
The model never produces a total, a unit cost or a margin."""
from __future__ import annotations
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path
from pydantic import ValidationError

from . import config, db, prices
from .ai import providers
from .ai.match import match_line
from .ai.schema import InvoiceIn
from .ai.validate import Issue, num, totals, unit_cost, validate

MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
EMPTY = {"supplier": "", "invoice_no": "", "date": "", "terms": None, "bill_to": None, "lines": [], "fees": [], "discounts": [], "printed_subtotal": None, "printed_total": ""}


def infer_store(bill_to: str | None) -> str | None:
    t = (bill_to or "").lower()
    with db.tx() as c:
        for r in c.execute("SELECT store_id,name FROM stores"):
            tail = r["name"].split("-")[-1].strip().lower()
            if tail and tail in t:
                return r["store_id"]
    return None


def extract_with_retry(provider, data: bytes, mime: str, filename: str, attempts: int = 2) -> tuple[dict | None, str | None]:
    """Validate the model's output against the schema; on failure tell the model what was wrong and retry once.
    Returns (extraction, None) or (None, reason) so the caller can fall back to manual entry."""
    feedback = None
    last = "unknown error"
    for _ in range(attempts):
        try:
            raw = provider.extract(data, mime, filename, feedback)
            return InvoiceIn.model_validate(raw).model_dump(), None
        except ValidationError as e:
            feedback = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:8])
            last = f"output did not match the schema: {feedback}"
        except providers.ProviderUnavailable as e:
            return None, str(e)
        except providers.ProviderError as e:
            last = str(e)
    return None, last


def analyze(extraction: dict, store: str | None) -> dict:
    """Recompute everything derived from the (possibly human-corrected) extraction."""
    issues = validate(extraction)
    with db.tx() as c:
        items = c.execute("SELECT code,variant,description,price FROM items WHERE store_id=%s AND active", (store,)).fetchall() if store else []
        dup = c.execute("SELECT id FROM purchases WHERE supplier=%s AND invoice_no=%s", (extraction.get("supplier"), extraction.get("invoice_no"))).fetchone()
    if not store:
        issues.append(Issue("ERROR", "NO_STORE", "header", "store could not be determined from Bill To: choose one"))
    if dup:
        issues.append(Issue("ERROR", "DUPLICATE_INVOICE", "header", f"invoice {extraction.get('invoice_no')} from {extraction.get('supplier')} is already saved (purchase {dup['id']})"))
    by_key = {(i["code"], i["variant"]): i for i in items}
    matches = []
    for i, l in enumerate(extraction["lines"], 1):
        choice = l.get("match_choice")
        if choice and choice.get("new"):
            m = {"status": "new", "confidence": 1.0, "code": None, "variant": None, "description": None, "candidates": [], "reason": "marked as a new item by the reviewer", "manual": True}
        elif choice and choice.get("code"):
            it = by_key.get((choice["code"], choice.get("variant") or "000"))
            m = {"status": "manual", "confidence": 1.0, "code": choice["code"], "variant": choice.get("variant") or "000", "description": it["description"] if it else None, "candidates": [], "manual": True}
        else:
            m = match_line(l, items)
        cases, upc, cc = num(l.get("cases")), num(l.get("units_per_case")), num(l.get("case_cost"))
        m["unit_cost"] = str(unit_cost(cc, upc)) if cc is not None and upc and upc > 0 else None
        it = by_key.get((m["code"], m["variant"])) if m["code"] else None
        m["current_price"] = str(it["price"]) if it else None
        if it and m["unit_cost"] is not None:
            price, uc = it["price"], Decimal(m["unit_cost"])
            m["margin_pct"] = str(((price - uc) / price * 100).quantize(Decimal("0.1")))
        else:
            m["margin_pct"] = None
        if m["status"] in ("uncertain",):
            issues.append(Issue("WARN", "MATCH_UNSURE", f"line {i}", f"'{l['description']}': please confirm the match ({m['description']}, confidence {m['confidence']})"))
        if m["status"] == "new":
            issues.append(Issue("WARN", "NEW_ITEM", f"line {i}", f"'{l['description']}' looks like a new item"))
        matches.append(m)
    t = totals(extraction)
    return {"issues": [x.to_dict() for x in issues], "matches": matches, "totals": {k: str(v) for k, v in t.items()}}


def create_from_upload(filename: str, data: bytes, store: str | None = None, provider=None) -> dict:
    ext = Path(filename).suffix.lower()
    if ext not in MIME:
        raise ValueError("unsupported file type: use PDF, JPG or PNG")
    if len(data) > 15_000_000:
        raise ValueError("file too large (15 MB max)")
    provider = provider or providers.get_provider()
    digest = hashlib.sha256(data).hexdigest()
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name)
    stored = config.UPLOAD_DIR / f"{digest[:12]}-{safe}"
    stored.write_bytes(data)
    ext_, err = extract_with_retry(provider, data, MIME[ext], Path(filename).name)
    extraction = ext_ or json.loads(json.dumps(EMPTY))
    st = store or infer_store(extraction.get("bill_to"))
    a = analyze(extraction, st) if ext_ else {"issues": [], "matches": []}
    status = "DRAFT" if ext_ else "NEEDS_MANUAL"
    with db.tx() as c:
        r = c.execute("""INSERT INTO invoice_drafts(file_name,sha256,stored_path,mime,store_id,provider,status,extraction,issues,matches,error)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                      (Path(filename).name, digest, str(stored), MIME[ext], st, provider.name, status, json.dumps(extraction), json.dumps(a["issues"]), json.dumps(a["matches"]), err)).fetchone()
    return get_draft(r["id"])


def get_draft(did: int) -> dict | None:
    with db.tx() as c:
        d = c.execute("SELECT * FROM invoice_drafts WHERE id=%s", (did,)).fetchone()
    if d and d["extraction"]:
        d["totals"] = {k: str(v) for k, v in totals(d["extraction"]).items()} if d["extraction"]["lines"] else {}
    return d


def list_drafts():
    with db.tx() as c:
        return c.execute("""SELECT id,file_name,store_id,provider,status,error,created_at,purchase_id,
                            (extraction->>'supplier') supplier,(extraction->>'invoice_no') invoice_no,(extraction->>'printed_total') printed_total,
                            (SELECT COUNT(*) FROM jsonb_array_elements(issues) x WHERE x->>'severity'='ERROR') errors FROM invoice_drafts ORDER BY id DESC""").fetchall()


def update_draft(did: int, extraction: dict, store: str | None) -> dict:
    d = get_draft(did)
    if not d or d["status"] == "SAVED":
        raise ValueError("draft not found or already saved")
    ext = InvoiceIn.model_validate({k: v for k, v in extraction.items() if k != "lines"} | {"lines": [{k: v for k, v in l.items() if k != "match_choice"} for l in extraction["lines"]]}).model_dump()
    for l, src in zip(ext["lines"], extraction["lines"]):
        if src.get("match_choice"):
            l["match_choice"] = src["match_choice"]
    a = analyze(ext, store)
    with db.tx() as c:
        c.execute("UPDATE invoice_drafts SET extraction=%s,store_id=%s,issues=%s,matches=%s,status='DRAFT',updated_at=now() WHERE id=%s",
                  (json.dumps(ext), store, json.dumps(a["issues"]), json.dumps(a["matches"]), did))
    return get_draft(did)


def save_purchase(did: int, override_errors: bool = False) -> dict:
    d = get_draft(did)
    if not d or d["status"] == "SAVED":
        raise ValueError("draft not found or already saved")
    a = analyze(d["extraction"], d["store_id"])
    errors = [i for i in a["issues"] if i["severity"] == "ERROR"]
    if errors and not override_errors:
        raise ValueError(f"{len(errors)} validation error(s) must be fixed or explicitly overridden: " + "; ".join(e["message"] for e in errors[:3]))
    ex, t = d["extraction"], totals(d["extraction"])
    with db.tx() as c:
        p = c.execute("""INSERT INTO purchases(store_id,supplier,invoice_no,invoice_date,subtotal,fees,discounts,total,printed_total,source_file,validation)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                      (d["store_id"], ex["supplier"], ex["invoice_no"], ex["date"], t["lines_sum"], t["fees"], t["discounts"], num(ex["printed_total"]),
                       num(ex["printed_total"]), d["file_name"], json.dumps({"issues": a["issues"], "overridden": bool(errors)}))).fetchone()
        for i, (l, m) in enumerate(zip(ex["lines"], a["matches"]), 1):
            c.execute("""INSERT INTO purchase_lines(purchase_id,line_no,item_code,variant,description,cases,units_per_case,case_cost,line_total,unit_cost,match_confidence,is_new_item,handwritten_note,match_status)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (p["id"], i, m["code"] or l.get("item_code"), m["variant"], l["description"], num(l["cases"]), num(l["units_per_case"]), num(l["case_cost"]), num(l["line_total"]),
                       m["unit_cost"], m["confidence"], m["status"] == "new", l.get("handwritten_note"), m["status"]))
        c.execute("UPDATE invoice_drafts SET status='SAVED',purchase_id=%s,updated_at=now() WHERE id=%s", (p["id"], did))
    return {"purchase_id": p["id"], "overridden": bool(errors)}


def margins(did: int, target: Decimal) -> list[dict]:
    """Margin at the current price, and a suggested price that reaches the target margin (rounded up to end in 9)."""
    d = get_draft(did)
    a = analyze(d["extraction"], d["store_id"])
    out = []
    for i, (l, m) in enumerate(zip(d["extraction"]["lines"], a["matches"])):
        if not m["code"] or m["unit_cost"] is None or m["current_price"] is None:
            continue
        uc, price = Decimal(m["unit_cost"]), Decimal(m["current_price"])
        sugg = prices.round_price(uc / (1 - target), "end_in_9_up")
        out.append({"line": i, "description": l["description"], "code": m["code"], "variant": m["variant"], "unit_cost": str(uc), "current_price": str(price),
                    "margin_pct": m["margin_pct"], "target_margin_pct": str((target * 100).quantize(Decimal("0.1"))), "suggested_price": str(sugg),
                    "suggested_margin_pct": str(((sugg - uc) / sugg * 100).quantize(Decimal("0.1"))), "needs_change": price < sugg})
    return out


def price_drafts(did: int, target: Decimal, lines: list[int] | None) -> dict | None:
    """Send suggested prices through Module 4 as a draft change for the invoice's store."""
    d = get_draft(did)
    rows = [r for r in margins(did, target) if r["needs_change"] and (lines is None or r["line"] in lines)]
    if not rows:
        return None
    return prices.create_draft(d["store_id"], [{"action": "update", "code": r["code"], "variant": r["variant"], "new_price": Decimal(r["suggested_price"])} for r in rows],
                               f"From invoice {d['extraction']['invoice_no']}: target margin {target * 100:.0f}%")


def list_purchases():
    with db.tx() as c:
        return c.execute("SELECT id,store_id,supplier,invoice_no,invoice_date,subtotal,fees,discounts,total,printed_total,validation->'overridden' overridden FROM purchases ORDER BY id DESC").fetchall()


def new_item_suggestions(did: int, target: Decimal) -> list[dict]:
    """Suggestions for every line of the invoice that did not match a price-list item."""
    from .ai.newitem import suggest
    d = get_draft(did)
    if not d or not d["store_id"]:
        raise ValueError("choose the store first")
    a = analyze(d["extraction"], d["store_id"])
    with db.tx() as c:
        items = c.execute("SELECT code,variant,description,dept_code,tax_group,price FROM items WHERE store_id=%s AND active", (d["store_id"],)).fetchall()
        defaults = {r["code"]: r["default_tax_group"] for r in c.execute("SELECT code,default_tax_group FROM departments")}
    out = []
    for i, (l, m) in enumerate(zip(d["extraction"]["lines"], a["matches"])):
        if m["status"] != "new":
            continue
        s = suggest(l, m["unit_cost"], items, defaults, target, prices.round_price)
        out.append({"line": i, "invoice_description": l["description"], "unit_cost": m["unit_cost"], **s})
    return out


def new_item_draft(did: int, chosen: list[dict]) -> dict | None:
    """Reviewed suggestions -> one 'add' draft for the invoice's store (module 4 validates it against the hub's rules)."""
    d = get_draft(did)
    if not d or not d["store_id"] or not chosen:
        return None
    its = [{"action": "add", "code": c["item_code"], "variant": c.get("variant") or "000", "new_price": Decimal(str(c["price"])), "description": c["description"],
            "dept_code": c["dept_code"], "tax_group": c["tax_group"], "min_age": int(c.get("min_age") or 0), "unit": c.get("unit") or "EA",
            "containers": int(c.get("containers") or 0)} for c in chosen]
    return prices.create_draft(d["store_id"], its, f"New items from invoice {d['extraction']['invoice_no']}")
