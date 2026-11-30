"""Module 5A: supplier invoice capture, review, margins, new-item suggestions."""
from __future__ import annotations
from decimal import Decimal
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from .. import auth, config, invoices, margins
from .common import J

router = APIRouter()


@router.get("/api/invoices/samples")
def invoice_samples():
    d = config.INVOICES_DIR
    return sorted(p.name for p in d.iterdir() if p.suffix.lower() in invoices.MIME) if d.exists() else []


@router.post("/api/invoices/upload")
async def invoice_upload(request: Request, file: UploadFile = File(...), store: Optional[str] = Form(None)):
    auth.require_store(request, store) if store else None
    data = await file.read()
    try:
        return J(invoices.create_from_upload(file.filename or "invoice", data, store))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/invoices/from-sample")
def invoice_from_sample(request: Request, name: str, store: Optional[str] = None):
    auth.require_store(request, store) if store else None
    p = config.INVOICES_DIR / Path(name).name          # no path traversal: only files inside invoices/
    if not p.is_file():
        raise HTTPException(404, "sample not found")
    return J(invoices.create_from_upload(p.name, p.read_bytes(), store))


@router.get("/api/invoices")
def invoice_list(request: Request):
    return J([d for d in invoices.list_drafts() if not d["store_id"] or auth.can_see(auth.current(request), d["store_id"])])


def _own_invoice(request: Request, did: int) -> None:
    if config.AUTH_ENABLED:
        d = invoices.get_draft(did)
        if d and d["store_id"]:
            auth.require_store(request, d["store_id"])


@router.get("/api/invoices/{did}")
def invoice_get(request: Request, did: int):
    _own_invoice(request, did)
    d = invoices.get_draft(did)
    if not d:
        raise HTTPException(404, "invoice not found")
    return J(d)


@router.get("/api/invoices/{did}/file")
def invoice_file(request: Request, did: int):
    _own_invoice(request, did)
    d = invoices.get_draft(did)
    if not d or not d["stored_path"] or not Path(d["stored_path"]).exists():
        raise HTTPException(404, "file not found")
    return FileResponse(d["stored_path"], media_type=d["mime"])


class InvoiceEdit(BaseModel):
    store: Optional[str] = None
    extraction: dict


@router.put("/api/invoices/{did}")
def invoice_update(request: Request, did: int, e: InvoiceEdit):
    _own_invoice(request, did)
    try:
        return J(invoices.update_draft(did, e.extraction, e.store))
    except (ValueError, Exception) as ex:
        raise HTTPException(400, str(ex)[:500])


@router.post("/api/invoices/{did}/save")
def invoice_save(request: Request, did: int, override: bool = False):
    _own_invoice(request, did)
    try:
        return J(invoices.save_purchase(did, override))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/api/invoices/{did}/margins")
def invoice_margins(request: Request, did: int, target: Decimal = Decimal("0.35")):
    _own_invoice(request, did)
    if not (Decimal("0") < target < Decimal("1")):
        raise HTTPException(400, "target margin must be between 0 and 1, e.g. 0.35")
    return J(invoices.margins(did, target))


class PriceDraftIn(BaseModel):
    target: Decimal = Decimal("0.35")
    lines: Optional[list[int]] = None


@router.post("/api/invoices/{did}/price-drafts")
def invoice_price_drafts(request: Request, did: int, p: PriceDraftIn):
    _own_invoice(request, did)
    r = invoices.price_drafts(did, p.target, p.lines)
    if r is None:
        raise HTTPException(409, "no line needs a price change at this target margin")
    return J(r)


@router.get("/api/invoices/{did}/new-items")
def invoice_new_items(request: Request, did: int, target: Decimal = Decimal("0.35")):
    """Bonus: proposed description, department and tax group for invoice lines that matched nothing in the price list."""
    _own_invoice(request, did)
    if not (Decimal("0") < target < Decimal("1")):
        raise HTTPException(400, "target margin must be between 0 and 1, e.g. 0.35")
    try:
        return J(invoices.new_item_suggestions(did, target))
    except ValueError as e:
        raise HTTPException(409, str(e))


class NewItemIn(BaseModel):
    item_code: str
    variant: str = "000"
    description: str
    dept_code: str
    tax_group: str
    price: Decimal
    unit: str = "EA"
    containers: int = 0
    min_age: int = 0


class NewItemsIn(BaseModel):
    items: list[NewItemIn]


@router.post("/api/invoices/{did}/new-item-drafts")
def invoice_new_item_drafts(request: Request, did: int, b: NewItemsIn):
    """The reviewed suggestions become an 'add' draft in the price-change flow (module 4)."""
    _own_invoice(request, did)
    try:
        r = invoices.new_item_draft(did, [i.model_dump() for i in b.items])
    except ValueError as e:
        raise HTTPException(400, str(e))
    if r is None:
        raise HTTPException(409, "nothing to add")
    return J(r)


@router.get("/api/purchases")
def purchases():
    return J(invoices.list_purchases())
