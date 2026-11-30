"""New-item suggestions: from an invoice line that matched nothing, propose a description (24 characters at most), a department and a tax group,
for a person to review. Nothing is sent to the hub from here: the reviewed suggestion becomes an 'add' draft in module 4, where the hub's own rules are checked.

How the proposal is made (all in code, so it can be checked):
  department  - the department most of the most-similar price-list items belong to (similarity-weighted vote over the top 5), with the supporting items shown
  tax group   - the group most of those items use; falls back to the department's default
  description - the invoice description, tidied (abbreviations kept, case normalised) and shortened at a word boundary to 24 characters
  price       - cost per unit / (1 - target margin), rounded up to end in 9 cents
The person can change any field before it becomes a draft."""
from __future__ import annotations
import re
from collections import defaultdict
from decimal import Decimal

from .match import score

MAX_DESC = 24
DROP = {"each", "per", "and", "the", "of"}


def short_description(text: str, limit: int = MAX_DESC) -> str:
    words = [w for w in re.sub(r"[^A-Za-z0-9 %/.&'#-]", " ", text).split() if w.lower() not in DROP]
    def tidy(w: str) -> str:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-z]+)", w)
        if m:
            return m.group(1) + m.group(2).lower()            # 12OZ -> 12oz
        return w if (w.isupper() and len(w) <= 3) or any(ch.isdigit() for ch in w) else w.capitalize()
    words = [tidy(w) for w in words]
    out = ""
    for w in words:
        cand = f"{out} {w}".strip()
        if len(cand) > limit:
            break
        out = cand
    return out or text.strip()[:limit]


def suggest(line: dict, unit_cost: str | None, items: list[dict], dept_defaults: dict[str, str], target: Decimal, round_price) -> dict:
    """items: price list rows of the store (code, variant, description, dept_code, tax_group, price)."""
    ranked = sorted(({"code": i["code"], "variant": i["variant"], "description": i["description"], "dept_code": i["dept_code"], "tax_group": i["tax_group"],
                      "score": round(score(line["description"], i["description"]), 3)} for i in items), key=lambda x: -x["score"])[:5]
    ranked = [r for r in ranked if r["score"] > 0.2]
    dept_votes, tax_votes = defaultdict(float), defaultdict(float)
    for r in ranked:
        dept_votes[r["dept_code"]] += r["score"]
        tax_votes[r["tax_group"]] += r["score"]
    dept = max(dept_votes, key=dept_votes.get) if dept_votes else None
    tax = None
    if dept:
        in_dept = {g: v for g, v in tax_votes.items() if any(r["dept_code"] == dept and r["tax_group"] == g for r in ranked)}
        tax = max(in_dept, key=in_dept.get) if in_dept else dept_defaults.get(dept)
    price = None
    if unit_cost is not None:
        price = str(round_price(Decimal(unit_cost) / (1 - target), "end_in_9_up"))
    code = (line.get("item_code") or "").strip() or None
    confidence = round(dept_votes[dept] / sum(dept_votes.values()), 2) if dept else 0.0
    reasons = [f"{r['description']} (dept {r['dept_code']}, {int(r['score'] * 100)}% similar)" for r in ranked[:3]]
    return {"item_code": code, "variant": "000", "description": short_description(line["description"]), "dept_code": dept, "tax_group": tax,
            "price": price, "unit": "EA", "containers": 0, "min_age": 0, "confidence": confidence,
            "basis": reasons, "can_add": bool(code and dept and tax and price),
            "missing": [n for n, v in (("item code (none printed on the invoice)", code), ("department", dept), ("tax group", tax), ("unit cost", price)) if not v]}
