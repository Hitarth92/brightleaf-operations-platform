#!/usr/bin/env python3
"""Scripted walk through the demo flows against the RUNNING platform (port 8100) and simulator.
Prints what happens at each step. Safe to re-run: it creates new drafts each time.
  python scripts/demo_flow.py [--base http://localhost:8100]"""
import argparse, json, subprocess, sys, time, urllib.request

ap = argparse.ArgumentParser(); ap.add_argument("--base", default="http://localhost:8100"); A = ap.parse_args()
PY = sys.executable


def call(path, method="GET", body=None):
    req = urllib.request.Request(A.base + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"_error": e.code, "detail": json.loads(e.read() or b"{}").get("detail")}


def sim(*a):
    return json.loads(subprocess.run([PY, "simulator/hub_sim.py", *a], capture_output=True, text=True).stdout)


def wait(fn, what, secs=40):
    for _ in range(secs * 2):
        v = fn()
        if v:
            return v
        time.sleep(0.5)
    raise SystemExit(f"timed out waiting for: {what}")


def step(t): print(f"\n=== {t}")


step("1. Bulk change: +5% on Snacks (dept 20), BL01, rounded up to end in 9")
prev = call("/api/changes/bulk/preview", "POST", {"stores": ["BL01"], "dept": "20", "pct": "5", "rounding": "end_in_9_up"})
for i in prev["BL01"][:3]: print(f"   {i['description']}: {i['old_price']} -> {i['new_price']}")
d = call("/api/changes/bulk", "POST", {"stores": ["BL01"], "dept": "20", "pct": "5", "rounding": "end_in_9_up", "note": "demo snacks +5%"})[0]
print("   draft", d["change_id"], d["status"], len(d["items"]), "items")
s = call(f"/api/changes/{d['id']}/send", "POST"); print("   sent ->", s["status"], s["file_name"])
again = call(f"/api/changes/{d['id']}/send", "POST"); print("   second send:", again.get("message"))
done = wait(lambda: (lambda c: c if c["status"] != "PENDING" else None)(call(f"/api/changes/{d['id']}")), "hub answer")
print("   hub answered:", done["status"])

step("2. A change the hub rejects (description longer than 24 characters), then fix and re-send")
item = call("/api/items?store=BL01&dept=11&limit=1")["rows"][0]
bad = call("/api/changes", "POST", {"store": "BL01", "items": [{"code": item["code"], "variant": item["variant"], "new_price": "4.99", "description": "This description is far too long for the hub"}]})
print("   platform pre-check says:", bad["items"][0]["issues"][0]["code"], bad["items"][0]["issues"][0]["message"])
call(f"/api/changes/{bad['id']}/send?force=true", "POST")
rej = wait(lambda: (lambda c: c if c["status"] not in ("PENDING", "SENDING") else None)(call(f"/api/changes/{bad['id']}")), "hub rejection")
print("   hub answered:", rej["status"], "|", rej["items"][0]["error_code"], rej["items"][0]["message"])
fix = call(f"/api/changes/{bad['id']}/resend-rejected", "POST"); print("   fix draft", fix["change_id"], "(supersedes", bad["change_id"] + ")")
call(f"/api/changes/{fix['id']}/items/{fix['items'][0]['id']}", "PATCH", {"description": "Shorter description"})
call(f"/api/changes/{fix['id']}/send", "POST")
ok = wait(lambda: (lambda c: c if c["status"] not in ("PENDING", "SENDING") else None)(call(f"/api/changes/{fix['id']}")), "hub applies fix")
print("   hub answered:", ok["status"])

step("3. Same file re-emitted and a damaged file (no duplicates, bad file quarantined)")
before = call("/api/dashboard?store=BL01&date=2026-10-05")["headline"]["total_sales"]
print("  ", sim("reemit", "TLOG_BL01_000040.xml")["result"]); print("  ", sim("damage", "TLOG_BL01_000040.xml")["result"])
rows = wait(lambda: (lambda r: r if {"TLOG_BL01_000040-1.xml", "TLOG_BL01_000040-damaged.xml"} <= {x["file_name"] for x in r} else None)(call("/api/imports?limit=20")), "imports")
for r in rows:
    if r["file_name"].startswith("TLOG_BL01_000040-"): print(f"   {r['file_name']}: {r['status']} | accepted={r['rows_accepted']} duplicates={r['rows_duplicate']} | {r['reason']}")
print("   day total unchanged:", before == call("/api/dashboard?store=BL01&date=2026-10-05")["headline"]["total_sales"])
print("\nDone. (Platform stop/restart catch-up: see docs/DEMO.md step 4.)")
