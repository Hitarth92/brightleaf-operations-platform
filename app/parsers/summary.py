"""SHIFT and EOD summaries, formats v2 (XML) and v3 (JSON)."""
from __future__ import annotations
import json
import xml.etree.ElementTree as ET
from datetime import datetime
from decimal import Decimal

from ..model import Summary, norm_dept
from ..money import ParseError, dec, minor, money
from .tlog_v2 import ts
from .tlog_v3 import local

Z = Decimal("0.00")


def parse_v2(data: bytes) -> Summary:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ParseError(f"malformed XML: {e}")
    if root.tag not in ("ShiftClose", "EndOfDay"):
        raise ParseError(f"unexpected root element {root.tag}")
    a = root.attrib
    try:
        s = Summary("SHIFT" if root.tag == "ShiftClose" else "EOD", a["storeId"],
                    datetime.strptime(a["businessDate"], "%Y-%m-%d").date(),
                    int(a.get("shiftNo", 0)), ts(a["closed"]) if a.get("closed") else None, "v2")
    except (KeyError, ValueError) as e:
        raise ParseError(f"bad header: {e}")
    for t in root.findall("./Tenders/Tender"):
        s.tenders[t.get("type").upper()] = (int(t.get("count")), money(t.get("amount")))
    for d in root.findall("./Departments/Department"):
        s.departments[norm_dept(d.get("code"))] = (d.get("name"), dec(d.get("qty")), money(d.get("amount")))
    for t in root.findall("./Taxes/Tax"):
        s.taxes[t.get("group")] = (money(t.get("taxable")), money(t.get("amount")))
    g = root.find("GiftCards")
    if g is not None:
        s.gift_load_count, s.gift_load_amount = int(g.get("loadCount")), money(g.get("loadAmount"))
    c = root.find("CashDrops")
    if c is not None:
        s.drop_count, s.drop_amount, s.drops_cancelled = int(c.get("count")), money(c.get("amount")), int(c.get("cancelledCount"))
    e = root.find("Exceptions")
    if e is not None:
        x = e.attrib
        s.exceptions = {
            "lineVoids": Decimal(x["lineVoids"]), "lineVoidAmount": money(x["lineVoidAmount"]),
            "cancelledTransactions": Decimal(x["cancelledTransactions"]), "cancelledAmount": money(x["cancelledAmount"]),
            "refunds": Decimal(x["refunds"]), "refundAmount": money(x["refundAmount"]), "noSales": Decimal(x["noSales"]),
        }
    ca = root.find("Cash")
    if ca is not None:
        s.opening_float, s.counted_cash = money(ca.get("openingFloat")), money(ca.get("countedCash"))
    for ch in root.findall("./AccountCharges/Charge"):
        s.account_charges.append((ch.get("account"), int(ch.get("seq")), money(ch.get("amount"))))
    t = root.find("Totals")
    if t is not None:
        s.totals = {"transactions": Decimal(t.get("transactions")), "net": money(t.get("netSales")),
                    "tax": money(t.get("tax")), "gift": money(t.get("giftCardLoads")), "grand": money(t.get("grandTotal"))}
    return s


def parse_v3(data: bytes) -> Summary:
    try:
        d = json.loads(data)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ParseError(f"malformed JSON: {e}")
    schema = str(d.get("schema", "")) if isinstance(d, dict) else ""
    if not (schema.startswith("shift/") or schema.startswith("endofday/")):
        raise ParseError("not a summary (schema field)")
    try:
        s = Summary("SHIFT" if schema.startswith("shift") else "EOD", d["store"],
                    datetime.strptime(d["businessDay"], "%Y-%m-%d").date(), int(d.get("shiftNo", 0)),
                    local(d["closedAt"]) if d.get("closedAt") else None, "v3")
        for p in d.get("payments", []):
            s.tenders[p["method"].upper()] = (int(p["count"]), minor(p["amountMinor"]))
        for x in d.get("departments", []):
            s.departments[norm_dept(x["department"])] = (x.get("name"), dec(x["quantity"]), minor(x["amountMinor"]))
        for x in d.get("taxes", []):
            s.taxes[x["code"]] = (minor(x["taxableMinor"]), minor(x["taxMinor"]))
        g = d.get("giftCards") or {}
        s.gift_load_count, s.gift_load_amount = int(g.get("loads", 0)), minor(g.get("loadAmountMinor", 0))
        c = d.get("cashDrops") or {}
        s.drop_count, s.drop_amount, s.drops_cancelled = int(c.get("count", 0)), minor(c.get("amountMinor", 0)), int(c.get("cancelled", 0))
        x = d.get("exceptions")
        if x:
            s.exceptions = {
                "lineVoids": Decimal(x["lineVoids"]), "lineVoidAmount": minor(x["lineVoidAmountMinor"]),
                "cancelledTransactions": Decimal(x["cancelledTransactions"]), "cancelledAmount": minor(x["cancelledAmountMinor"]),
                "refunds": Decimal(x["refunds"]), "refundAmount": minor(x["refundAmountMinor"]), "noSales": Decimal(x["noSales"]),
            }
        if d.get("cash"):
            s.opening_float, s.counted_cash = minor(d["cash"]["openingFloatMinor"]), minor(d["cash"]["countedMinor"])
        for ch in d.get("accountCharges") or []:      # absent in some files: treated as empty
            s.account_charges.append((ch["accountId"], int(ch["sequenceNo"]), minor(ch["amountMinor"])))
        if d.get("totals"):
            t = d["totals"]
            s.totals = {"transactions": Decimal(t["transactions"]), "net": minor(t["netMinor"]), "tax": minor(t["taxMinor"]),
                        "gift": minor(t["giftCardLoadsMinor"]), "grand": minor(t["grandMinor"])}
    except (KeyError, ValueError, TypeError) as e:
        raise ParseError(f"bad summary: {e!r}")
    return s
