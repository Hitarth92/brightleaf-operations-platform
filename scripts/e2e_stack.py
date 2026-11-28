#!/usr/bin/env python3
"""Throwaway stack for browser tests: own database schema, own hub folders, simulator replaying everything at once,
platform on port 8120. Never touches the live database or the live hub folders. Runs until it is stopped.
   .venv/bin/python scripts/e2e_stack.py"""
import os, shutil, signal, subprocess, sys, time
from pathlib import Path
import psycopg
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
RUN = ROOT / "runtime" / "e2e"
PORT = os.environ.get("E2E_PORT", "8120")
shutil.rmtree(RUN, ignore_errors=True); RUN.mkdir(parents=True)
base = dotenv_values(ROOT / ".env")["DATABASE_URL"]
with psycopg.connect(base, autocommit=True) as c:
    c.execute("DROP SCHEMA IF EXISTS e2e_stack CASCADE"); c.execute("CREATE SCHEMA e2e_stack")
env = {**os.environ, "HUB_OUTBOX": str(RUN / "hub/outbox"), "HUB_INBOX": str(RUN / "hub/inbox"), "POLL_SECONDS": "1",
       "HUB_SIM_PORT": "8767", "AI_PROVIDER": os.environ.get("E2E_AI_PROVIDER", "local"), "UPLOAD_DIR": str(RUN / "uploads"),
       "DATABASE_URL": base + ("&" if "?" in base else "?") + "options=-csearch_path%3De2e_stack"}
sim = subprocess.Popen([sys.executable, "simulator/hub_sim.py", "run", "--source", "../data_package/outbox", "--outbox", str(RUN / "hub/outbox"),
                        "--inbox", str(RUN / "hub/inbox"), "--state", str(RUN / "sim_state.json"), "--log", str(RUN / "sim.log"), "--day-seconds", "0"],
                       cwd=ROOT, env=env, stdout=open(RUN / "sim.out", "w"), stderr=subprocess.STDOUT)
api = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", PORT], cwd=ROOT, env=env, stdout=open(RUN / "api.log", "w"), stderr=subprocess.STDOUT)


def stop(*_):
    for p in (api, sim):
        p.terminate()
    for p in (api, sim):
        try: p.wait(10)
        except Exception: p.kill()
    sys.exit(0)


signal.signal(signal.SIGTERM, stop); signal.signal(signal.SIGINT, stop)
while api.poll() is None and sim.poll() is None:
    time.sleep(1)
stop()
