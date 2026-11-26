"""Transaction log format v2 (XML)."""
from __future__ import annotations
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal

from ..model import Batch, CashDrop, GiftLoad, Line, TaxLine, Tender, Totals, Txn, norm_dept
from ..money import ParseError, dec, money, q2

FMT = "v2"


def ts(s: str) -> datetime:
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        raise ParseError(f"invalid timestamp: {s!r}")


def _txn(el: ET.Element) -> Txn:
    a = el.attrib
    try:
        t = Txn(
            seq=int(a["seq"]), txn_type=a["type"], status=a["status"], device=a["device"],
            staff=a["staff"], shift=int(a["shift"]), started=ts(a["start"]),
            ended=ts(a["end"]) if a.get("end") else None,
            original_seq=int(a["originalSeq"]) if a.get("originalSeq") else None,
        )
    except KeyError as e:
        raise ParseError(f"missing attribute {e} on Transaction")
    except ValueError as e:
        raise ParseError(f"bad integer on Transaction: {e}")
    for c in el:
        ca = c.attrib
        if c.tag == "ItemLine":
            qty = dec(ca["qty"], "qty")
            unit = money(ca["unitPrice"], "unitPrice")
            amount = money(ca["amount"], "amount")
            t.lines.append(Line(
                line_no=int(ca["line"]), item_code=ca.get("itemCode"), variant=ca.get("variant"),
                description=ca.get("desc", ""), dept_code=norm_dept(ca["dept"]), qty=qty,
                unit_price=unit, amount=amount, tax_group=ca.get("taxGroup"),
                is_void=ca.get("status") == "VOID",
                amount_recomputed_mismatch=q2(qty * unit) != amount,
            ))
        elif c.tag == "GiftCardLine":
            t.gift_loads.append(GiftLoad(int(ca["line"]), ca["action"].upper(), ca.get("cardLast4"), money(ca["amount"])))
        elif c.tag == "Tax":
            t.taxes.append(TaxLine(ca["group"], money(ca["taxable"]), money(ca["amount"])))
        elif c.tag == "Tender":
            t.tenders.append(Tender(
                tender_type=ca["type"].upper(), amount=money(ca["amount"]),
                tendered=money(ca["tendered"]) if "tendered" in ca else None,
                change=money(ca["change"]) if "change" in ca else None,
                card_type=ca.get("cardType"), last4=ca.get("last4"), auth=ca.get("auth"),
                wallet=ca.get("wallet"), gift_card_last4=ca.get("cardLast4"), account_id=ca.get("account"),
            ))
        elif c.tag == "Total":
            t.totals = Totals(money(ca["net"]), money(ca["tax"]), money(ca["giftCardLoads"]), money(ca["total"]))
        elif c.tag == "CashDrop":
            t.cash_drop = CashDrop(ca.get("envelope"), money(ca["amount"]), ca.get("status", "OK").upper() == "CANCELLED")
    return t


def _header(root: ET.Element) -> dict:
    a = root.attrib
    try:
        return dict(store=a["storeId"], date=datetime.strptime(a["businessDate"], "%Y-%m-%d").date(),
                    seq=int(a["batchSeq"]), created=ts(a["created"]), count=int(a["recordCount"]))
    except (KeyError, ValueError) as e:
        raise ParseError(f"bad TransactionLog header: {e}")


def parse(data: bytes) -> Batch:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ParseError(f"malformed XML: {e}")
    if root.tag != "TransactionLog":
        raise ParseError(f"unexpected root element {root.tag}")
    h = _header(root)
    b = Batch(h["store"], h["date"], h["seq"], h["created"], FMT, h["count"])
    for el in root.findall("Transaction"):
        ref = f"seq {el.attrib.get('seq', '?')}"
        try:
            b.txns.append(_txn(el))
        except (ParseError, KeyError, ValueError) as e:
            b.bad_records.append((ref, str(e)))
    return b


_TXN_RE = re.compile(rb"<Transaction\b[^>]*?(?:/>|>.*?</Transaction>)", re.S)
_HDR_RE = re.compile(rb"<TransactionLog\b[^>]*>", re.S)


def salvage(data: bytes) -> Batch:
    """Best-effort read of a damaged file: keep only fully closed <Transaction> elements.
    The caller marks the result as partial and flags the day for review."""
    m = _HDR_RE.search(data)
    if not m:
        raise ParseError("no readable TransactionLog header")
    root = ET.fromstring(m.group(0).rstrip(b">") + b"/>")
    h = _header(root)
    b = Batch(h["store"], h["date"], h["seq"], h["created"], FMT, h["count"], truncated=True)
    for tm in _TXN_RE.finditer(data):
        try:
            b.txns.append(_txn(ET.fromstring(tm.group(0))))
        except Exception as e:  # noqa: BLE001 - damaged input, record and move on
            b.bad_records.append(("unreadable transaction", str(e)))
    return b
