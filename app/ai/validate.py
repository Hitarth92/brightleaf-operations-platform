"""Deterministic invoice checks. Exact Decimal arithmetic, no model involved.
The checks never alter what was extracted: they only report differences, so a human decides."""
from __future__ import annotations
import re
from dataclasses import dataclass, asdict
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from ..money import q2

Z = Decimal("0.00")


@dataclass
class Issue:
    severity: str          # ERROR blocks saving until reviewed; WARN is informational
    code: str
    where: str             # "header", "line 6", "fees"
    message: str
    expected: str | None = None
    found: str | None = None

    def to_dict(self):
        return asdict(self)


def num(s, field="number") -> Decimal | None:
    if s is None:
        return None
    try:
        return Decimal(str(s).replace(",", "").replace("$", "").strip())
    except InvalidOperation:
        return None


def unit_cost(case_cost: Decimal, units: Decimal) -> Decimal:
    """unit cost = case cost / units per case, kept to 4 decimals (some costs are fractions of a cent)."""
    return (case_cost / units).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def totals(inv: dict) -> dict:
    lines = [num(l.get("line_total")) for l in inv["lines"]]
    sub = sum((x for x in lines if x is not None), Z)
    fees = sum((num(f["amount"]) or Z for f in inv.get("fees", [])), Z)
    disc = sum((num(f["amount"]) or Z for f in inv.get("discounts", [])), Z)
    return {"lines_sum": sub, "fees": fees, "discounts": disc, "computed_total": sub + fees + disc}


def validate(inv: dict) -> list[Issue]:
    out: list[Issue] = []
    add = lambda *a, **k: out.append(Issue(*a, **k))
    for key in ("supplier", "invoice_no"):
        if not (inv.get(key) or "").strip():
            add("ERROR", "MISSING_FIELD", "header", f"{key} is empty")
    try:
        datetime.strptime(inv.get("date") or "", "%Y-%m-%d")
    except ValueError:
        add("ERROR", "BAD_DATE", "header", f"date is not a valid yyyy-mm-dd: {inv.get('date')!r}")
    if not inv["lines"]:
        add("ERROR", "NO_LINES", "lines", "no invoice lines were extracted")
    for i, l in enumerate(inv["lines"], 1):
        w = f"line {i}"
        cases, upc, cc, lt = num(l.get("cases")), num(l.get("units_per_case")), num(l.get("case_cost")), num(l.get("line_total"))
        if None in (cases, upc, cc, lt):
            add("ERROR", "UNREADABLE_NUMBER", w, f"a quantity or amount on '{l.get('description')}' is missing or not a number")
            continue
        if upc <= 0 or cases <= 0:
            add("ERROR", "BAD_QUANTITY", w, "cases and units per case must be greater than zero")
            continue
        calc = q2(cases * cc)
        if calc != lt:
            note = f" Handwritten note: {l['handwritten_note']!r}." if l.get("handwritten_note") else ""
            add("ERROR", "LINE_TOTAL", w, f"{l.get('description')}: {cases} x {cc} = {calc}, but the line total is {lt}.{note}", str(calc), str(lt))
        code = l.get("item_code")
        if code and not re.fullmatch(r"\d{12}", code):
            add("WARN", "CODE_FORMAT", w, f"item code {code!r} is not 12 digits")
    t = totals(inv)
    sub = num(inv.get("printed_subtotal"))
    if sub is not None and sub != t["lines_sum"]:
        add("ERROR", "SUBTOTAL", "header", f"lines add up to {t['lines_sum']} but the printed subtotal is {sub}", str(t["lines_sum"]), str(sub))
    tot = num(inv.get("printed_total"))
    if tot is None:
        add("ERROR", "UNREADABLE_NUMBER", "header", "printed total is missing")
    elif tot != t["computed_total"]:
        add("ERROR", "INVOICE_TOTAL", "header",
            f"subtotal {t['lines_sum']} + fees {t['fees']} + discounts {t['discounts']} = {t['computed_total']}, but the printed total is {tot} (difference {tot - t['computed_total']})",
            str(t["computed_total"]), str(tot))
    for f in inv.get("fees", []):                               # e.g. "Container deposit 240 x 0.10"
        m = re.search(r"(\d+)\s*x\s*(\d+\.\d+)", f["name"])
        if m and num(f["amount"]) is not None and q2(Decimal(m[1]) * Decimal(m[2])) != num(f["amount"]):
            add("ERROR", "FEE_MATH", "fees", f"'{f['name']}' should be {q2(Decimal(m[1]) * Decimal(m[2]))} but is {f['amount']}")
    for d in inv.get("discounts", []):
        if (num(d["amount"]) or Z) > 0:
            add("WARN", "DISCOUNT_SIGN", "discounts", f"discount '{d['name']}' is positive; discounts should be negative")
    return out
