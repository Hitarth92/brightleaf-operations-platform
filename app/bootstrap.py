"""Load master data (stores, devices, staff, business accounts) from the package's master files."""
from __future__ import annotations
import csv
from . import config


def load_master(conn) -> None:
    with open(config.MASTER_DIR / "stores.csv", newline="") as f:
        for r in csv.DictReader(f):
            conn.execute("""INSERT INTO stores(store_id,name,address,city,state,timezone) VALUES (%s,%s,%s,%s,%s,%s)
                            ON CONFLICT (store_id) DO UPDATE SET name=EXCLUDED.name""",
                         (r["store_id"], r["store_name"], r["address"], r["city"], r["state"], r["timezone"]))
    with open(config.MASTER_DIR / "devices.csv", newline="") as f:
        for r in csv.DictReader(f):
            conn.execute("""INSERT INTO devices(store_id,device_id,device_type,display_name) VALUES (%s,%s,%s,%s)
                            ON CONFLICT DO NOTHING""", (r["store_id"], r["device_id"], r["device_type"], r["display_name"]))
    with open(config.MASTER_DIR / "staff.csv", newline="") as f:
        for r in csv.DictReader(f):
            conn.execute("INSERT INTO staff(store_id,staff_id,name,role) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                         (r["store_id"], r["staff_id"], r["name"], r["role"]))
    # Self-checkout kiosks record staff id 0 (unattended).
    for r in conn.execute("SELECT store_id FROM stores").fetchall():
        sid = r["store_id"]
        conn.execute("INSERT INTO staff(store_id,staff_id,name,role) VALUES (%s,'0','Unattended (self-checkout)','Kiosk') ON CONFLICT DO NOTHING", (sid,))
    if config.BUSINESS_ACCOUNTS_CSV.exists():
        with open(config.BUSINESS_ACCOUNTS_CSV, newline="") as f:
            for r in csv.DictReader(f):
                conn.execute("""INSERT INTO business_accounts(account_id,business_name,home_store,credit_limit,terms,status)
                                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (account_id) DO NOTHING""",
                             (r["account_id"], r["business_name"], r["home_store"], r["credit_limit"], r["terms"], r["status"]))
