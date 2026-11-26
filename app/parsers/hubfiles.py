"""PRICELIST export and ACK / REJ files (always XML)."""
from __future__ import annotations
import xml.etree.ElementTree as ET
from datetime import datetime

from ..model import ChangeResult, ItemResult, PriceItem, PriceList, norm_dept
from ..money import ParseError, dec, money
from .tlog_v2 import ts


def parse_pricelist(data: bytes) -> PriceList:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ParseError(f"malformed XML: {e}")
    if root.tag != "PriceList":
        raise ParseError(f"unexpected root element {root.tag}")
    try:
        taxes = {t.get("code"): (dec(t.get("ratePercent")), t.get("description")) for t in root.findall("./TaxGroups/TaxGroup")}
        depts = {norm_dept(d.get("code")): (d.get("name"), d.get("defaultTaxGroup"), int(d.get("minAge", 0))) for d in root.findall("./Departments/Department")}
        items = [PriceItem(i.get("code"), i.get("variant", "000"), i.get("description"), norm_dept(i.get("dept")),
                           money(i.get("price")), i.get("taxGroup"), int(i.get("minAge", 0)), i.get("unit", "EA"),
                           int(i.get("containers", 0)), i.get("active", "Y") == "Y") for i in root.findall("./Items/Item")]
        return PriceList(root.attrib["storeId"], ts(root.attrib["exported"]), taxes, depts, items)
    except (KeyError, ValueError, TypeError) as e:
        raise ParseError(f"bad price list: {e!r}")


def parse_change_result(data: bytes) -> ChangeResult:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise ParseError(f"malformed XML: {e}")
    a = root.attrib
    try:
        if root.tag == "ChangeAck":
            r = ChangeResult("ACK", a["changeId"], a["storeId"], ts(a["processed"]), a["result"])
            for i in root.findall("ItemResult"):
                r.items.append(ItemResult(i.get("code"), i.get("variant", ""), i.get("action"), i.get("result"),
                                          i.get("errorCode"), i.get("message")))
            return r
        if root.tag == "ChangeReject":
            return ChangeResult("REJ", a["changeId"], a["storeId"], ts(a["processed"]), "REJECTED",
                                a.get("errorCode"), a.get("message"))
    except KeyError as e:
        raise ParseError(f"missing attribute {e}")
    raise ParseError(f"unexpected root element {root.tag}")
