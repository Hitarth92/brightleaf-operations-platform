"""Field-level evaluation of invoice extraction on every provided invoice.

  python -m eval.run_eval --provider local        # offline baseline (text PDFs only)
  python -m eval.run_eval --provider anthropic    # needs ANTHROPIC_API_KEY
  python -m eval.run_eval --provider fixture      # pipeline check only: feeds the ground truth in, so extraction accuracy is meaningless
Writes eval/results_<provider>.json and .md"""
from __future__ import annotations
import argparse
import json
from collections import defaultdict
from pathlib import Path

from app import config, db, invoices
from app.ai import providers
from app.ai.validate import num, validate

HERE = Path(__file__).resolve().parent
LINE_FIELDS = ("item_code", "description", "cases", "units_per_case", "case_cost", "line_total")


def norm(s):
    return " ".join(str(s).lower().split()) if s is not None else None


def eq(field, a, b):
    if field in ("cases", "units_per_case", "case_cost", "line_total"):
        return num(a) is not None and num(a) == num(b)
    return norm(a) == norm(b)


def run(provider_name: str) -> dict:
    truth = {i["file"]: i for i in json.loads((HERE / "invoice_ground_truth.json").read_text())["invoices"]}
    mtruth = json.loads((HERE / "matching_truth.json").read_text())
    prov = providers.get_provider(provider_name)
    with db.tx() as c:
        items = {s: c.execute("SELECT code,variant,description,price FROM items WHERE store_id=%s AND active", (s,)).fetchall() for s in ("BL01", "BL02")}
    field_ok, field_n = defaultdict(int), defaultdict(int)
    per_invoice, unavailable = [], []
    detect = {}
    top1 = auto = auto_ok = new_n = new_ok = 0
    for f, t in sorted(truth.items()):
        p = config.INVOICES_DIR / f
        mime = invoices.MIME[p.suffix.lower()]
        ex, err = invoices.extract_with_retry(prov, p.read_bytes(), mime, f)
        # validators must catch the planted problems regardless of who extracted
        if ex is None:
            unavailable.append({"file": f, "reason": err})
            for k in ("supplier", "invoice_no", "date", "printed_total"):
                field_n[k] += 1
            for ln in t["lines"]:
                for k in LINE_FIELDS:
                    field_n["line." + k] += 1
            per_invoice.append({"file": f, "extracted": False, "reason": err})
            continue
        hits, n = 0, 0
        for k, tk in (("supplier", "supplier"), ("invoice_no", "invoice_no"), ("date", "date"), ("printed_total", "total")):
            ok = eq(k, ex[k], t[tk]) if k != "printed_total" else num(ex[k]) == num(t["total"])
            field_ok[k] += ok; field_n[k] += 1; hits += ok; n += 1
        for i, tl in enumerate(t["lines"]):
            xl = ex["lines"][i] if i < len(ex["lines"]) else {}
            for k in LINE_FIELDS:
                ok = bool(xl) and eq(k, xl.get(k), tl.get(k))
                field_ok["line." + k] += ok; field_n["line." + k] += 1; hits += ok; n += 1
        line_count_ok = len(ex["lines"]) == len(t["lines"])
        issues = [i for i in validate(ex) if i.severity == "ERROR"]
        detect[f] = sorted({i.code for i in issues})
        # matching on the lines that were extracted
        st = t["store"]
        a = invoices.analyze(ex, st)
        for i, (xl, m) in enumerate(zip(ex["lines"], a["matches"])):
            desc = xl["description"]
            exp = (mtruth.get(f) or {}).get(desc, "__code__")
            if exp == "__code__":
                continue
            if exp:
                top1 += bool(m["candidates"] and m["candidates"][0]["code"] == exp)
                if m["status"] == "fuzzy":
                    auto += 1; auto_ok += m["code"] == exp
            else:
                new_n += 1; new_ok += m["status"] == "new"
        per_invoice.append({"file": f, "extracted": True, "fields_correct": hits, "fields_total": n, "line_count_ok": line_count_ok, "validation_errors": detect[f]})
    expected_catch = {"CascadeBeverage_CBC-55190.pdf": "INVOICE_TOTAL", "GreenlineSupply_GHS-30418.jpg": "LINE_TOTAL"}
    caught = {f: (c in detect.get(f, [])) if f in detect else None for f, c in expected_catch.items()}
    clean_ok = {f: (detect[f] == []) for f in detect if f not in expected_catch}
    tot_ok, tot_n = sum(field_ok.values()), sum(field_n.values())
    res = {"provider": provider_name, "extracted_invoices": len(truth) - len(unavailable), "total_invoices": len(truth),
           "field_accuracy_all_fields": f"{tot_ok}/{tot_n}", "field_accuracy_pct": round(100 * tot_ok / tot_n, 1) if tot_n else None,
           "fields": {k: f"{field_ok[k]}/{field_n[k]}" for k in sorted(field_n)},
           "validators_caught_planted_errors": caught, "clean_invoices_without_false_errors": clean_ok,
           "matching": {"retail_lines_top1_correct": top1, "auto_accepted": auto, "auto_accepted_correct": auto_ok, "new_items": new_n, "new_items_detected": new_ok},
           "not_extracted": unavailable, "per_invoice": per_invoice}
    return res


def to_md(r: dict) -> str:
    L = [f"# Invoice extraction evaluation: provider `{r['provider']}`", "",
         f"- Invoices extracted: **{r['extracted_invoices']}/{r['total_invoices']}**",
         f"- Field-level accuracy over ALL expected fields (unextracted invoices count as wrong): **{r['field_accuracy_all_fields']} ({r['field_accuracy_pct']}%)**", ""]
    if r["provider"] == "fixture":
        L += ["> The fixture provider feeds the ground truth in. This run checks the validators and matcher, NOT extraction accuracy.", ""]
    L += ["| Field | Correct |", "|---|---|"] + [f"| {k} | {v} |" for k, v in r["fields"].items()]
    L += ["", "## Planted problems caught by code (not by the model)"] + [f"- {f}: {'caught' if v else ('NOT extracted' if v is None else 'MISSED')}" for f, v in r["validators_caught_planted_errors"].items()]
    m = r["matching"]
    L += ["", "## Matching (lines without a printed code, from the extracted invoices)",
          f"- correct item ranked first: {m['retail_lines_top1_correct']}", f"- auto-accepted: {m['auto_accepted']} (correct: {m['auto_accepted_correct']})",
          f"- new items flagged: {m['new_items_detected']}/{m['new_items']}", "", "## Not extracted"]
    L += [f"- {x['file']}: {x['reason']}" for x in r["not_extracted"]] or ["- none"]
    L += ["", "## Per invoice"] + [f"- {p['file']}: " + (f"{p['fields_correct']}/{p['fields_total']} fields, line count {'ok' if p['line_count_ok'] else 'WRONG'}, validation errors {p['validation_errors']}" if p["extracted"] else f"not extracted ({p['reason']})") for p in r["per_invoice"]]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="local")
    a = ap.parse_args()
    r = run(a.provider)
    (HERE / f"results_{a.provider}.json").write_text(json.dumps(r, indent=2))
    (HERE / f"results_{a.provider}.md").write_text(to_md(r))
    print(to_md(r))
