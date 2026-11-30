"""Read-only screens: health, dashboard, transactions, reconciliation, imports, loss prevention, margins, CSV export."""
from __future__ import annotations
import asyncio
import json
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse

from .. import auth, config, db, exports, lossprev, margins, queries, reconcile, runtime
from .common import J

router = APIRouter()


@router.get("/api/health")
def health():
    return {"ok": True, "watching": str(config.HUB_OUTBOX), "paused": bool(runtime.watcher and runtime.watcher.paused)}


@router.get("/api/stores")
def stores(request: Request):
    return J([r for r in queries.stores() if auth.can_see(auth.current(request), r["store_id"]) or not config.AUTH_ENABLED])


@router.get("/api/dates")
def dates(request: Request, store: Optional[str] = None):
    return queries.available_dates(auth.scope_store(request, store))


@router.get("/api/dashboard")
def dashboard(store: str, date: date):
    return J(queries.dashboard(store, date))


@router.get("/api/transactions")
def transactions(request: Request, store: Optional[str] = None, date_from: Optional[date] = None, date_to: Optional[date] = None,
                 dept: Optional[str] = None, tender: Optional[str] = None, event_type: Optional[str] = None,
                 q: Optional[str] = None, status: Optional[str] = None, limit: int = Query(100, le=500), offset: int = 0):
    store = auth.scope_store(request, store)
    return J(queries.search_transactions(store, date_from, date_to, dept, tender, event_type, q, status, limit, offset))


@router.get("/api/transactions/{store}/{seq}")
def transaction(store: str, seq: int):
    r = queries.transaction_detail(store, seq)
    if r is None:
        raise HTTPException(404, "transaction not found")
    return J(r)


@router.get("/api/reconciliation/calendar")
def recon_calendar(request: Request):
    return [r for r in reconcile.status_calendar() if auth.can_see(auth.current(request), r["store"])]


@router.get("/api/reconciliation")
def recon(store: str, date: date):
    return J(reconcile.reconcile_eod(store, date))


@router.get("/api/imports")
def imports(limit: int = 100, status: Optional[str] = None):
    with db.tx() as c:
        rows = c.execute("""SELECT id,file_name,file_kind,format_version,store_id,business_date,batch_seq,status,reason,rows_accepted,rows_duplicate,rows_flagged,rows_rejected,imported_at
                            FROM import_files WHERE (%s::text IS NULL OR status=%s::text) ORDER BY id DESC LIMIT %s""", (status, status, limit)).fetchall()
    return J(rows)


@router.get("/api/quarantine")
def quarantine():
    with db.tx() as c:
        return J(c.execute("SELECT * FROM quarantine ORDER BY id DESC").fetchall())


@router.get("/api/flags")
def flags(request: Request, kind: Optional[str] = None, store: Optional[str] = None, limit: int = 300):
    store = auth.scope_store(request, store)
    with db.tx() as c:
        return J(c.execute("""SELECT kind,severity,store_id,txn_seq,detail FROM import_flags WHERE (%s::text IS NULL OR kind=%s::text)
                              AND (%s::text IS NULL OR store_id=%s::text) ORDER BY id DESC LIMIT %s""", (kind, kind, store, store, limit)).fetchall())


@router.get("/api/flags/summary")
def flag_summary():
    with db.tx() as c:
        return J(c.execute("SELECT kind,COUNT(*) n FROM import_flags GROUP BY 1 ORDER BY 2 DESC").fetchall())


@router.get("/api/stream")
async def stream():
    """Server-sent events: tells the browser when a new file has been imported so it can refresh."""
    def latest_import_id() -> int:
        with db.tx() as c:
            return c.execute("SELECT COALESCE(MAX(id),0) m FROM import_files").fetchone()["m"]

    async def gen():
        last = None
        while True:
            m = await asyncio.to_thread(latest_import_id)   # blocking DB call must not stall the event loop
            if m != last:
                last = m
                yield f"data: {json.dumps({'last_import_id': m})}\n\n"
            else:
                yield ": keepalive\n\n"
            await asyncio.sleep(1.5)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/api/lossprev")
def loss_prevention(request: Request, store: str, date: date, refresh: bool = False):
    return J(lossprev.daily_summary(store, date, refresh=refresh))


@router.get("/api/export/reconciliation.csv")
def export_reconciliation(request: Request, store: str, date: date):
    auth.require_store(request, store)
    body = exports.eod_reconciliation_csv(store, date)
    return Response(body, media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="reconciliation_{store}_{date}.csv"'})


@router.get("/api/margins/monthly")
def monthly_margin(request: Request, month: str, store: Optional[str] = None):
    try:
        return J(margins.monthly(month, auth.scope_store(request, store)))
    except ValueError as e:
        raise HTTPException(400, str(e))
