"""Transaction log format v3 (JSON)."""
from __future__ import annotations
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from ..model import Batch, CashDrop, GiftLoad, Line, TaxLine, Tender, Totals, Txn, norm_dept
from ..money import ParseError, dec, minor, q2

FMT = "v3"
DEFAULT_TZ = ZoneInfo("America/Los_Angeles")


def local(s: str, tz=DEFAULT_TZ) -> datetime:
    """ISO timestamp with offset -> store-local naive wall clock (v2 uses local time too)."""
    try:
        return datetime.fromisoformat(s).astimezone(tz).replace(tzinfo=None)
    except (ValueError, TypeError):
        raise ParseError(f"invalid timestamp: {s!r}")


def _txn(d: dict) -> Txn:
    try:
        t = Txn(
            seq=int(d["sequenceNo"]), txn_type=d["kind"].upper(), status=d["state"].upper(),
            device=d["terminal"], staff=str(d["operator"]), shift=int(d["shiftNo"]),
            started=local(d["startedAt"]), ended=local(d["endedAt"]) if d.get("endedAt") else None,
            original_seq=int(d["refundOf"]) if d.get("refundOf") is not None else None,
        )
    except KeyError as e:
        raise ParseError(f"missing field {e}")
    for ln in d.get("lines", []):
        if ln.get("lineType") == "giftcard":
            t.gift_loads.append(GiftLoad(int(ln["lineNo"]), ln["action"].upper(), ln.get("cardSuffix"), minor(ln["amountMinor"], "gift card amount")))
            continue
        qty = dec(ln["quantity"], "quantity")
        unit = minor(ln["unitPriceMinor"], "unitPriceMinor")
        amount = minor(ln["extendedMinor"], "extendedMinor")
        t.lines.append(Line(
            line_no=int(ln["lineNo"]), item_code=ln.get("sku"), variant=ln.get("variant"),
            description=ln.get("text", ""), dept_code=norm_dept(ln["department"]), qty=qty,
            unit_price=unit, amount=amount, tax_group=ln.get("taxCode"), is_void=bool(ln.get("voided")),
            amount_recomputed_mismatch=q2(qty * unit) != amount,
        ))
    for x in d.get("taxes", []):
        t.taxes.append(TaxLine(x["code"], minor(x["taxableMinor"]), minor(x["taxMinor"])))
    for p in d.get("payments", []):
        t.tenders.append(Tender(
            tender_type=p["method"].upper(), amount=minor(p["amountMinor"]),
            tendered=minor(p["tenderedMinor"]) if "tenderedMinor" in p else None,
            change=minor(p["changeMinor"]) if "changeMinor" in p else None,
            card_type=p.get("network"), last4=p.get("panSuffix"), auth=p.get("approval"),
            wallet=p.get("wallet"), gift_card_last4=p.get("cardSuffix"), account_id=p.get("accountId"),
        ))
    if "totals" in d:
        x = d["totals"]
        t.totals = Totals(minor(x["netMinor"]), minor(x["taxMinor"]), minor(x["giftCardLoadsMinor"]), minor(x["grandMinor"]))
    if "drop" in d:
        x = d["drop"]
        t.cash_drop = CashDrop(str(x.get("envelopeNo")), minor(x["amountMinor"]), bool(x.get("cancelled")))
    return t


def parse(data: bytes) -> Batch:
    try:
        doc = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ParseError(f"malformed JSON: {e}")
    if not isinstance(doc, dict) or not str(doc.get("schema", "")).startswith("tlog/"):
        raise ParseError("not a transaction log (schema field)")
    try:
        b = Batch(doc["store"], datetime.strptime(doc["businessDay"], "%Y-%m-%d").date(), int(doc["batch"]["seq"]),
                  local(doc["batch"]["createdAt"]), FMT, int(doc["batch"]["records"]))
    except (KeyError, ValueError) as e:
        raise ParseError(f"bad header: {e}")
    for d in doc.get("transactions", []):
        ref = f"seq {d.get('sequenceNo', '?')}"
        try:
            b.txns.append(_txn(d))
        except (ParseError, KeyError, ValueError, TypeError) as e:
            b.bad_records.append((ref, str(e)))
    return b
