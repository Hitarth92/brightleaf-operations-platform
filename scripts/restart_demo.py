#!/usr/bin/env python3
"""Live proof of 'platform stopped, hub keeps writing, platform restarts and catches up without duplicates'.
Starts its own simulator and platform on port 8110 (so it does not disturb a running demo) with a throwaway
database schema. Takes about two minutes.   python scripts/restart_demo.py"""
import json, os, signal, subprocess, sys, time, urllib.request, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "runtime" / "restart_demo"
PORT = 8110
shutil.rmtree(RUN, ignore_errors=True); RUN.mkdir(parents=True)
env = {**os.environ, "HUB_OUTBOX": str(RUN / "hub/outbox"), "HUB_INBOX": str(RUN / "hub/inbox"), "POLL_SECONDS": "1", "HUB_SIM_PORT": "8766"}
import psycopg
from dotenv import dotenv_values
base = dotenv_values(ROOT / ".env")["DATABASE_URL"]
with psycopg.connect(base, autocommit=True) as c:
    c.execute("DROP SCHEMA IF EXISTS restart_demo CASCADE"); c.execute("CREATE SCHEMA restart_demo")
env["DATABASE_URL"] = base + ("&" if "?" in base else "?") + "options=-csearch_path%3Drestart_demo"


def get(path):
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=10) as r:
        return json.loads(r.read())


def start_api():
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)], cwd=ROOT, env=env, stdout=open(RUN / "api.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(60):
        try:
            get("/api/health"); return p
        except Exception:
            time.sleep(0.5)
    raise SystemExit("platform did not start")


def count():
    return len(get("/api/imports?limit=1000"))


sim = subprocess.Popen([sys.executable, "simulator/hub_sim.py", "run", "--source", "../data_package/outbox", "--outbox", str(RUN / "hub/outbox"), "--inbox", str(RUN / "hub/inbox"),
                        "--state", str(RUN / "sim.json"), "--log", str(RUN / "sim.log"), "--day-seconds", "6"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
try:
    api = start_api(); print("platform started; hub is replaying (one business day per 6 seconds)")
    time.sleep(22); n1 = count(); print(f"after 22s: platform has imported {n1} files")
    api.send_signal(signal.SIGKILL); api.wait(); print("PLATFORM KILLED (hard stop, no clean shutdown)")
    time.sleep(25)
    emitted = len(list((RUN / "hub/outbox").iterdir())); print(f"25s later the hub has written {emitted} files while the platform was down")
    api = start_api(); print("platform restarted")
    while len(list((RUN / "hub/outbox").iterdir())) < 287:
        time.sleep(2)
    for _ in range(60):
        if count() >= 287: break
        time.sleep(1)
    imps = get("/api/imports?limit=1000")
    cal = get("/api/reconciliation/calendar")
    with psycopg.connect(env["DATABASE_URL"]) as c:
        dup = c.execute("SELECT COUNT(*) FROM (SELECT store_id,seq FROM transactions GROUP BY 1,2 HAVING COUNT(*)>1) x").fetchone()[0]
        tx = c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    st = {}
    for r in imps: st[r["status"]] = st.get(r["status"], 0) + 1
    print(f"RESULT: {len(imps)} files imported {st}; {tx} transactions; duplicate transactions: {dup}")
    cs = {}
    for r in cal: cs[r["status"]] = cs.get(r["status"], 0) + 1
    print("reconciliation:", cs)
    ok = len(imps) == 287 and dup == 0 and tx == 5133 and cs == {"Matched": 22, "Mismatch": 4, "Review required": 2}
    print("PASS" if ok else "FAIL")
    api.send_signal(signal.SIGTERM); sys.exit(0 if ok else 1)
finally:
    sim.send_signal(signal.SIGTERM)
    with psycopg.connect(base, autocommit=True) as c:
        c.execute("DROP SCHEMA IF EXISTS restart_demo CASCADE")
