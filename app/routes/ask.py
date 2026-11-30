"""Module 5B: ask your stores."""
from __future__ import annotations
from fastapi import APIRouter, Request
from pydantic import BaseModel

from .. import auth, config
from .. import ask as askmod
from .common import J

router = APIRouter()


class AskIn(BaseModel):
    question: str


@router.post("/api/ask")
def ask_stores(request: Request, b: AskIn):
    u = auth.current(request)
    allowed = None if not config.AUTH_ENABLED or u is None else auth.allowed_stores(u)
    return J(askmod.ask(b.question, None if allowed is None else sorted(allowed)))
