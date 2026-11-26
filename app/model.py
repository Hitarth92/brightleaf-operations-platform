"""Common internal model. Every parser (v2 XML, v3 JSON, any future v4) returns these."""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Optional


@dataclass
class Line:
    line_no: int
    item_code: Optional[str]
    variant: Optional[str]
    description: str
    dept_code: str
    qty: Decimal
    unit_price: Decimal
    amount: Decimal
    tax_group: Optional[str]
    is_void: bool = False
    amount_recomputed_mismatch: bool = False


@dataclass
class GiftLoad:
    line_no: int
    action: str  # LOAD
    card_last4: Optional[str]
    amount: Decimal


@dataclass
class TaxLine:
    tax_group: str
    taxable: Decimal
    tax: Decimal


@dataclass
class Tender:
    tender_type: str
    amount: Decimal
    tendered: Optional[Decimal] = None
    change: Optional[Decimal] = None
    card_type: Optional[str] = None
    last4: Optional[str] = None
    auth: Optional[str] = None
    wallet: Optional[str] = None
    gift_card_last4: Optional[str] = None
    account_id: Optional[str] = None


@dataclass
class Totals:
    net: Decimal
    tax: Decimal
    gift_card_loads: Decimal
    grand: Decimal


@dataclass
class CashDrop:
    envelope: Optional[str]
    amount: Decimal
    cancelled: bool


@dataclass
class Txn:
    seq: int
    txn_type: str       # SALE REFUND NO_SALE CASH_DROP
    status: str         # COMPLETED CANCELLED
    device: str
    staff: str
    shift: int
    started: datetime   # store-local wall clock, naive
    ended: Optional[datetime]
    original_seq: Optional[int] = None
    lines: list[Line] = field(default_factory=list)
    gift_loads: list[GiftLoad] = field(default_factory=list)
    taxes: list[TaxLine] = field(default_factory=list)
    tenders: list[Tender] = field(default_factory=list)
    totals: Optional[Totals] = None
    cash_drop: Optional[CashDrop] = None


@dataclass
class Batch:
    store_id: str
    business_date: date
    batch_seq: int
    created: datetime
    fmt: str
    record_count: int
    txns: list[Txn] = field(default_factory=list)
    bad_records: list[tuple[str, str]] = field(default_factory=list)   # (ref, reason)
    truncated: bool = False


@dataclass
class Summary:
    kind: str            # SHIFT or EOD
    store_id: str
    business_date: date
    shift_no: int        # 0 for EOD
    closed: Optional[datetime]
    fmt: str
    tenders: dict[str, tuple[int, Decimal]] = field(default_factory=dict)
    departments: dict[str, tuple[str, Decimal, Decimal]] = field(default_factory=dict)  # code -> name, qty, amount
    taxes: dict[str, tuple[Decimal, Decimal]] = field(default_factory=dict)
    gift_load_count: int = 0
    gift_load_amount: Decimal = Decimal("0.00")
    drop_count: int = 0
    drop_amount: Decimal = Decimal("0.00")
    drops_cancelled: int = 0
    exceptions: dict[str, Decimal] = field(default_factory=dict)
    opening_float: Optional[Decimal] = None
    counted_cash: Optional[Decimal] = None
    account_charges: list[tuple[str, int, Decimal]] = field(default_factory=list)
    totals: Optional[dict[str, Decimal]] = None   # transactions, net, tax, gift, grand


@dataclass
class PriceItem:
    code: str
    variant: str
    description: str
    dept_code: str
    price: Decimal
    tax_group: str
    min_age: int
    unit: str
    containers: int
    active: bool


@dataclass
class PriceList:
    store_id: str
    exported: datetime
    tax_groups: dict[str, tuple[Decimal, str]]
    departments: dict[str, tuple[str, str, int]]   # code -> name, default tax, min age
    items: list[PriceItem]


@dataclass
class ItemResult:
    code: str
    variant: str
    action: str
    result: str
    error_code: Optional[str] = None
    message: Optional[str] = None


@dataclass
class ChangeResult:
    kind: str            # ACK or REJ
    change_id: str
    store_id: str
    processed: datetime
    result: str          # APPLIED PARTIAL REJECTED ALREADY_APPLIED
    error_code: Optional[str] = None
    message: Optional[str] = None
    items: list[ItemResult] = field(default_factory=list)


def norm_dept(code: str) -> str:
    """Departments are '10' in v2 and '010' in v3. Normalise to no zero padding."""
    s = str(code).strip()
    s = s.lstrip("0")
    return s or "0"
