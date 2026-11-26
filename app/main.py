from __future__ import annotations
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware

from . import accounts, bootstrap, config, db, invoices, lossprev, prices, queries, reconcile
from .watcher import Watcher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
watcher: Watcher | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global watcher
    db.migrate()
    with db.tx() as c:
        bootstrap.load_master(c)
    config.HUB_OUTBOX.mkdir(parents=True, exist_ok=True)
    config.HUB_INBOX.mkdir(parents=True, exist_ok=True)
    prices.recover_sending()
    watcher = Watcher()
    watcher.start()
    yield
    watcher.stop()


app = FastAPI(title="Brightleaf Operations Platform", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def J(obj):
    """Decimal -> string so money never passes through a float."""
    return jsonable_encoder(obj, custom_encoder={Decimal: str})


@app.get("/api/health")
def health():
    return {"ok": True, "watching": str(config.HUB_OUTBOX), "paused": bool(watcher and watcher.paused)}


@app.get("/api/stores")
def stores():
    return J(queries.stores())


@app.get("/api/dates")
def dates(store: Optional[str] = None):
    return queries.available_dates(store)


@app.get("/api/dashboard")
def dashboard(store: str, date: date):
    return J(queries.dashboard(store, date))


@app.get("/api/transactions")
def transactions(store: Optional[str] = None, date_from: Optional[date] = None, date_to: Optional[date] = None,
                 dept: Optional[str] = None, tender: Optional[str] = None, event_type: Optional[str] = None,
                 q: Optional[str] = None, status: Optional[str] = None, limit: int = Query(100, le=500), offset: int = 0):
    return J(queries.search_transactions(store, date_from, date_to, dept, tender, event_type, q, status, limit, offset))


@app.get("/api/transactions/{store}/{seq}")
def transaction(store: str, seq: int):
    r = queries.transaction_detail(store, seq)
    if r is None:
        raise HTTPException(404, "transaction not found")
    return J(r)


@app.get("/api/reconciliation/calendar")
def recon_calendar():
    return reconcile.status_calendar()


@app.get("/api/reconciliation")
def recon(store: str, date: date):
    return J(reconcile.reconcile_eod(store, date))


@app.get("/api/imports")
def imports(limit: int = 100, status: Optional[str] = None):
    with db.tx() as c:
        rows = c.execute("""SELECT id,file_name,file_kind,format_version,store_id,business_date,batch_seq,status,reason,rows_accepted,rows_duplicate,rows_flagged,rows_rejected,imported_at
                            FROM import_files WHERE (%s::text IS NULL OR status=%s::text) ORDER BY id DESC LIMIT %s""", (status, status, limit)).fetchall()
    return J(rows)


@app.get("/api/quarantine")
def quarantine():
    with db.tx() as c:
        return J(c.execute("SELECT * FROM quarantine ORDER BY id DESC").fetchall())


@app.get("/api/flags")
def flags(kind: Optional[str] = None, store: Optional[str] = None, limit: int = 300):
    with db.tx() as c:
        return J(c.execute("""SELECT kind,severity,store_id,txn_seq,detail FROM import_flags WHERE (%s::text IS NULL OR kind=%s::text)
                              AND (%s::text IS NULL OR store_id=%s::text) ORDER BY id DESC LIMIT %s""", (kind, kind, store, store, limit)).fetchall())


@app.get("/api/flags/summary")
def flag_summary():
    with db.tx() as c:
        return J(c.execute("SELECT kind,COUNT(*) n FROM import_flags GROUP BY 1 ORDER BY 2 DESC").fetchall())


@app.get("/api/stream")
async def stream():
    """Server-sent events: tells the browser when a new file has been imported so it can refresh."""
    async def gen():
        last = None
        while True:
            with db.tx() as c:
                m = c.execute("SELECT COALESCE(MAX(id),0) m FROM import_files").fetchone()["m"]
            if m != last:
                last = m
                yield f"data: {json.dumps({'last_import_id': m})}\n\n"
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(1.5)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ------------------------------------------------------------- price list
@app.get("/api/departments")
def departments():
    return J(prices.departments())


@app.get("/api/items")
def items(store: Optional[str] = None, q: Optional[str] = None, dept: Optional[str] = None, tax_group: Optional[str] = None,
          age: Optional[int] = None, active: Optional[bool] = None, limit: int = 200, offset: int = 0):
    return J(prices.list_items(store, q, dept, tax_group, age, active, limit, offset))


class ItemIn(BaseModel):
    action: str = "update"
    code: str
    variant: str = "000"
    new_price: Optional[Decimal] = None
    description: Optional[str] = None
    dept_code: Optional[str] = None
    tax_group: Optional[str] = None
    min_age: Optional[int] = None
    unit: Optional[str] = None
    containers: Optional[int] = None


class DraftIn(BaseModel):
    store: str
    items: list[ItemIn]
    note: Optional[str] = None


class BulkIn(BaseModel):
    stores: list[str]
    dept: Optional[str] = None
    q: Optional[str] = None
    tax_group: Optional[str] = None
    pct: Optional[Decimal] = None
    delta: Optional[Decimal] = None
    rounding: str = "cent"
    note: Optional[str] = None


@app.post("/api/changes/bulk/preview")
def bulk_preview(b: BulkIn):
    try:
        return J(prices.preview_bulk(b.stores, b.dept, b.q, b.pct, b.delta, b.rounding, b.tax_group))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/changes/bulk")
def bulk_create(b: BulkIn):
    """Creates one draft per store (the hub takes one store per file)."""
    try:
        prev = prices.preview_bulk(b.stores, b.dept, b.q, b.pct, b.delta, b.rounding, b.tax_group)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return J([prices.create_draft(st, its, b.note or "bulk price change") for st, its in prev.items() if its])


@app.post("/api/changes")
def create_change(d: DraftIn):
    if d.store not in prices.STORES:
        raise HTTPException(400, "unknown store")
    try:
        return J(prices.create_draft(d.store, [i.model_dump() for i in d.items], d.note))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/changes")
def changes(store: Optional[str] = None, status: Optional[str] = None):
    return J(prices.list_changes(store, status))


@app.get("/api/changes/{rid}")
def change(rid: int):
    r = prices.get_change(rid)
    if not r:
        raise HTTPException(404, "change not found")
    return J(r)


class ItemPatch(BaseModel):
    new_price: Optional[Decimal] = None
    description: Optional[str] = None
    variant: Optional[str] = None
    dept_code: Optional[str] = None
    tax_group: Optional[str] = None


@app.patch("/api/changes/{rid}/items/{item_id}")
def patch_item(rid: int, item_id: int, p: ItemPatch):
    try:
        return J(prices.edit_item(rid, item_id, p.model_dump(exclude_unset=True)))
    except ValueError as e:
        raise HTTPException(400 if "decimal" in str(e) else 409, str(e))


@app.delete("/api/changes/{rid}/items/{item_id}")
def delete_item(rid: int, item_id: int):
    try:
        return J(prices.remove_item(rid, item_id))
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/changes/{rid}/send")
def send(rid: int, force: bool = False):
    try:
        return J(prices.send_change(rid, force))
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/changes/{rid}/resend-rejected")
def resend(rid: int):
    try:
        return J(prices.resend_rejected(rid))
    except ValueError as e:
        raise HTTPException(409, str(e))


# ------------------------------------------------------ business accounts
@app.get("/api/accounts")
def accounts_list():
    return J(accounts.list_accounts())


@app.get("/api/accounts/{account_id}")
def account_detail(account_id: str):
    return J({"charges": accounts.charges_for(account_id), "payments": accounts.payments_for(account_id)})


class PaymentIn(BaseModel):
    paid_on: date
    amount: Decimal
    reference: Optional[str] = None


@app.post("/api/accounts/{account_id}/payments")
def account_payment(account_id: str, p: PaymentIn):
    if p.amount <= 0:
        raise HTTPException(400, "amount must be positive")
    try:
        return J(accounts.add_payment(account_id, p.paid_on, p.amount, p.reference))
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/accounts/{account_id}/statement")
def account_statement(account_id: str, month: str, format: str = "json"):
    try:
        s = accounts.statement(account_id, month)
    except KeyError:
        raise HTTPException(404, "account not found")
    return HTMLResponse(accounts.statement_html(s)) if format == "html" else J(s)


# ------------------------------------------------------- invoices (5A)
@app.get("/api/invoices/samples")
def invoice_samples():
    d = config.INVOICES_DIR
    return sorted(p.name for p in d.iterdir() if p.suffix.lower() in invoices.MIME) if d.exists() else []


@app.post("/api/invoices/upload")
async def invoice_upload(file: UploadFile = File(...), store: Optional[str] = Form(None)):
    data = await file.read()
    try:
        return J(invoices.create_from_upload(file.filename or "invoice", data, store))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/invoices/from-sample")
def invoice_from_sample(name: str, store: Optional[str] = None):
    p = config.INVOICES_DIR / Path(name).name          # no path traversal: only files inside invoices/
    if not p.is_file():
        raise HTTPException(404, "sample not found")
    return J(invoices.create_from_upload(p.name, p.read_bytes(), store))


@app.get("/api/invoices")
def invoice_list():
    return J(invoices.list_drafts())


@app.get("/api/invoices/{did}")
def invoice_get(did: int):
    d = invoices.get_draft(did)
    if not d:
        raise HTTPException(404, "invoice not found")
    return J(d)


@app.get("/api/invoices/{did}/file")
def invoice_file(did: int):
    d = invoices.get_draft(did)
    if not d or not d["stored_path"] or not Path(d["stored_path"]).exists():
        raise HTTPException(404, "file not found")
    return FileResponse(d["stored_path"], media_type=d["mime"])


class InvoiceEdit(BaseModel):
    store: Optional[str] = None
    extraction: dict


@app.put("/api/invoices/{did}")
def invoice_update(did: int, e: InvoiceEdit):
    try:
        return J(invoices.update_draft(did, e.extraction, e.store))
    except (ValueError, Exception) as ex:
        raise HTTPException(400, str(ex)[:500])


@app.post("/api/invoices/{did}/save")
def invoice_save(did: int, override: bool = False):
    try:
        return J(invoices.save_purchase(did, override))
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/invoices/{did}/margins")
def invoice_margins(did: int, target: Decimal = Decimal("0.35")):
    if not (Decimal("0") < target < Decimal("1")):
        raise HTTPException(400, "target margin must be between 0 and 1, e.g. 0.35")
    return J(invoices.margins(did, target))


class PriceDraftIn(BaseModel):
    target: Decimal = Decimal("0.35")
    lines: Optional[list[int]] = None


@app.post("/api/invoices/{did}/price-drafts")
def invoice_price_drafts(did: int, p: PriceDraftIn):
    r = invoices.price_drafts(did, p.target, p.lines)
    if r is None:
        raise HTTPException(409, "no line needs a price change at this target margin")
    return J(r)


@app.get("/api/purchases")
def purchases():
    return J(invoices.list_purchases())


# ------------------------------------------------ loss prevention (5C)
@app.get("/api/lossprev")
def loss_prevention(store: str, date: date, refresh: bool = False):
    return J(lossprev.daily_summary(store, date, refresh=refresh))


# ----------------------------------------------- built web app (npm run build in web/)
_dist = Path(__file__).resolve().parent.parent / "web" / "dist"
if _dist.exists():
    from fastapi.staticfiles import StaticFiles
    app.mount("/", StaticFiles(directory=_dist, html=True), name="web")
