"""Match invoice lines to price list items.
1. exact item code (a printed code that is not in the price list is a NEW item; it is never fuzzy-matched)
2. description: abbreviation expansion + token overlap + string similarity, with a confidence score and top candidates.
The same scorer is used whether or not an LLM extracted the lines, so matching is checkable on its own."""
from __future__ import annotations
import re
from difflib import SequenceMatcher

ABBREV = {"z": "oz", "#": "lb", "lbs": "lb", "lg": "large", "dz": "dozen", "doz": "dozen", "pln": "plain", "evry": "everything", "blueb": "blueberry",
          "crois": "croissant", "ban": "banana", "sltd": "salted", "chs": "cheese", "ched": "cheddar", "blk": "block", "grk": "greek", "yog": "yogurt",
          "mlk": "milk", "whl": "whole", "cinn": "cinnamon", "lf": "loaf", "wht": "white", "choc": "chocolate", "pc": "pc", "ct": "ct", "pk": "pk"}
EXPAND = {"cc": ["chocolate", "chip"], "1/2g": ["half", "gallon"], "1/2": ["half"]}
STOP = {"and", "the", "of", "each", "per"}
UNITS = {"oz", "lb", "ml", "l", "ct", "pc", "gal", "g", "pk"}


def tokens(s: str) -> list[str]:
    s = s.lower().replace("#", " lb ").replace("%", "% ")
    s = re.sub(r"(\d)(oz|lb|ml|l|ct|pc|gal|g|z)\b", r"\1 \2", s)
    out = []
    for t in re.findall(r"[a-z0-9%/.]+", s):
        if re.fullmatch(r"\d+(sl|pk|ct|cs)", t) or re.fullmatch(r"\d+dz", t):      # pack-count tokens: 10sl, 24pk, 1dz
            continue
        out += EXPAND.get(t, [ABBREV.get(t, t)])
    return out


def _tok_match(a: str, b: str) -> bool:
    return a == b or (len(a) >= 4 and (b.startswith(a) or a.startswith(b)))


def score(desc: str, cand: str) -> float:
    a, b = [t for t in tokens(desc)], [t for t in tokens(cand)]
    if not a or not b:
        return 0.0
    sa, sb = [t for t in a if t not in STOP], [t for t in b if t not in STOP]
    hit_a = sum(1 for t in sa if any(_tok_match(t, u) for u in sb))
    hit_b = sum(1 for u in sb if any(_tok_match(t, u) for t in sa))
    overlap = (hit_a + hit_b) / (len(sa) + len(sb)) if sa and sb else 0.0           # Dice over tokens
    seq = SequenceMatcher(None, " ".join(sorted(sa)), " ".join(sorted(sb))).ratio()
    nums_a = {t for t in sa if re.fullmatch(r"\d+(\.\d+)?", t)}
    nums_b = {t for t in sb if re.fullmatch(r"\d+(\.\d+)?", t)}
    pen = 0.15 if nums_a and nums_b and not (nums_a & nums_b) else 0.0                 # sizes disagree (32 oz vs 12 oz)
    words_a = {t for t in sa if t.isalpha() and t not in UNITS}
    words_b = {t for t in sb if t.isalpha() and t not in UNITS}
    shared_word = any(_tok_match(x, y) for x in words_a for y in words_b)
    sc = max(0.0, 0.75 * overlap + 0.25 * seq - pen)
    return sc if shared_word else sc * 0.4          # sharing only a size such as "12 oz" is not a match


AUTO, SUGGEST = 0.80, 0.50


def match_line(line: dict, items: list[dict]) -> dict:
    """items: price list rows for ONE store: code, variant, description, price."""
    code = (line.get("item_code") or "").strip()
    by_code = [i for i in items if i["code"] == code] if code else []
    if code:
        if by_code:
            best = max(by_code, key=lambda i: score(line["description"], i["description"]) if len(by_code) > 1 else 0)
            return {"status": "exact", "confidence": 1.0, "code": best["code"], "variant": best["variant"], "description": best["description"], "candidates": []}
        return {"status": "new", "confidence": 0.0, "code": None, "variant": None, "description": None, "candidates": [],
                "reason": f"code {code} is printed on the invoice but is not in the price list: new item"}
    ranked = sorted(({"code": i["code"], "variant": i["variant"], "description": i["description"], "score": round(score(line["description"], i["description"]), 3)} for i in items),
                    key=lambda c: -c["score"])[:3]
    top = ranked[0] if ranked else None
    if top and top["score"] >= AUTO and (len(ranked) < 2 or top["score"] - ranked[1]["score"] >= 0.08):
        return {"status": "fuzzy", "confidence": top["score"], "code": top["code"], "variant": top["variant"], "description": top["description"], "candidates": ranked}
    if top and top["score"] >= SUGGEST:
        return {"status": "uncertain", "confidence": top["score"], "code": top["code"], "variant": top["variant"], "description": top["description"], "candidates": ranked,
                "reason": "confidence below the auto-accept threshold or close to another candidate: please confirm"}
    return {"status": "new", "confidence": top["score"] if top else 0.0, "code": None, "variant": None, "description": None, "candidates": ranked,
            "reason": "no price list item is similar enough: probably a new item"}
