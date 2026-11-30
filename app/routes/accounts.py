"""Business accounts: read-only against the hub, local payments, statements."""
from __future__ import annotations
import json
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .. import accounts
from .common import J

router = APIRouter()


@router.get("/api/accounts")
def accounts_list():
    return J(accounts.list_accounts())


@router.get("/api/accounts/{account_id}")
def account_detail(account_id: str):
    return J({"charges": accounts.charges_for(account_id), "payments": accounts.payments_for(account_id)})


class PaymentIn(BaseModel):
    paid_on: date
    amount: Decimal
    reference: Optional[str] = None


@router.post("/api/accounts/{account_id}/payments")
def account_payment(account_id: str, p: PaymentIn):
    if p.amount <= 0:
        raise HTTPException(400, "amount must be positive")
    try:
        return J(accounts.add_payment(account_id, p.paid_on, p.amount, p.reference))
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/api/accounts/{account_id}/statement")
def account_statement(account_id: str, month: str, format: str = "json"):
    try:
        s = accounts.statement(account_id, month)
    except KeyError:
        raise HTTPException(404, "account not found")
    return HTMLResponse(accounts.statement_html(s)) if format == "html" else J(s)
