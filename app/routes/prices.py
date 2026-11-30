"""Module 4: price list, bulk and single changes, sending to the hub, hub results."""
from __future__ import annotations
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from .. import auth, config, prices
from .common import J

router = APIRouter()


@router.get("/api/departments")
def departments():
    return J(prices.departments())


@router.get("/api/items")
def items(request: Request, store: Optional[str] = None, q: Optional[str] = None, dept: Optional[str] = None, tax_group: Optional[str] = None,
          age: Optional[int] = None, active: Optional[bool] = None, limit: int = 200, offset: int = 0):
    store = auth.scope_store(request, store)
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


@router.post("/api/changes/bulk/preview")
def bulk_preview(request: Request, b: BulkIn):
    for st in b.stores:
        auth.require_store(request, st)
    try:
        return J(prices.preview_bulk(b.stores, b.dept, b.q, b.pct, b.delta, b.rounding, b.tax_group))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/api/changes/bulk")
def bulk_create(request: Request, b: BulkIn):
    """Creates one draft per store (the hub takes one store per file)."""
    for st in b.stores:
        auth.require_store(request, st)
    try:
        prev = prices.preview_bulk(b.stores, b.dept, b.q, b.pct, b.delta, b.rounding, b.tax_group)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return J([prices.create_draft(st, its, b.note or "bulk price change") for st, its in prev.items() if its])


@router.post("/api/changes")
def create_change(request: Request, d: DraftIn):
    auth.require_store(request, d.store)
    if d.store not in prices.STORES:
        raise HTTPException(400, "unknown store")
    try:
        return J(prices.create_draft(d.store, [i.model_dump() for i in d.items], d.note))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/changes")
def changes(request: Request, store: Optional[str] = None, status: Optional[str] = None):
    return J(prices.list_changes(auth.scope_store(request, store), status))


def _own_change(request: Request, rid: int) -> None:
    """A manager may only touch changes for their own store."""
    if config.AUTH_ENABLED:
        r = prices.get_change(rid)
        if r:
            auth.require_store(request, r["store_id"])


@router.get("/api/changes/{rid}")
def change(request: Request, rid: int):
    _own_change(request, rid)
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


@router.patch("/api/changes/{rid}/items/{item_id}")
def patch_item(request: Request, rid: int, item_id: int, p: ItemPatch):
    _own_change(request, rid)
    try:
        return J(prices.edit_item(rid, item_id, p.model_dump(exclude_unset=True)))
    except ValueError as e:
        raise HTTPException(400 if "decimal" in str(e) else 409, str(e))


@router.delete("/api/changes/{rid}/items/{item_id}")
def delete_item(request: Request, rid: int, item_id: int):
    _own_change(request, rid)
    try:
        return J(prices.remove_item(rid, item_id))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/api/changes/{rid}/send")
def send(request: Request, rid: int, force: bool = False):
    _own_change(request, rid)
    try:
        return J(prices.send_change(rid, force))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/api/changes/{rid}/resend-rejected")
def resend(request: Request, rid: int):
    _own_change(request, rid)
    try:
        return J(prices.resend_rejected(rid))
    except ValueError as e:
        raise HTTPException(409, str(e))
