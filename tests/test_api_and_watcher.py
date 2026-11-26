import shutil
from decimal import Decimal
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app import db, reset
from app.watcher import Watcher
from app.main import app

PKG = Path(__file__).resolve().parents[2] / "data_package" / "outbox"


@pytest.fixture(scope="module")
def client(full_db):
    # note: the module fixture below re-imports through the API's own watcher is not needed; DB already loaded
    with TestClient(app) as c:
        yield c


def test_dashboard_sample_day_matches_independent_calculation(client):
    r = client.get("/api/dashboard", params={"store": "BL01", "date": "2026-10-05"}).json()
    h = r["headline"]
    assert Decimal(h["total_sales"]) == Decimal("2542.05")
    assert Decimal(h["counter_sales"]) == Decimal("1918.52") and Decimal(h["self_checkout_sales"]) == Decimal("623.53")
    assert h["transactions"] == 207 and Decimal(h["average_basket"]) == Decimal("12.34")
    assert Decimal(h["gift_card_loads"]) == Decimal("225.00")
    assert {t["tender_type"] for t in r["tenders"]} == {"CARD", "CASH", "MOBILE", "ACCOUNT", "GIFT"}
    assert sum(Decimal(x["net"]) for x in r["hourly"]) == Decimal("2542.05")
    assert sum(Decimal(d["amount"]) for d in r["departments"]) == Decimal("2542.05")
    # watch list newest first, with staff and device
    times = [w["occurred_local"] for w in r["watch"]]
    assert times == sorted(times, reverse=True) and r["watch"][0]["device_id"]


def test_dashboard_marks_incomplete_days(client):
    r = client.get("/api/dashboard", params={"store": "BL02", "date": "2026-10-07"}).json()
    assert r["data_quality"]["incomplete_files"][0]["file_name"] == "TLOG_BL02_000047.xml"


def test_unknown_department_shows_as_its_own_flagged_row(client):
    r = client.get("/api/dashboard", params={"store": "BL02", "date": "2026-10-06"}).json()
    d77 = [d for d in r["departments"] if d["dept_code"] == "77"]
    assert d77 and d77[0]["is_known"] is False


def test_transaction_search_and_detail(client):
    r = client.get("/api/transactions", params={"store": "BL01", "event_type": "refund", "date_from": "2026-10-01", "date_to": "2026-10-14"}).json()
    assert r["total"] == 19 and all(x["txn_type"] == "REFUND" for x in r["rows"])
    d = client.get("/api/transactions/BL01/101816").json()
    assert d["transaction"]["original_seq"] == 199731 and any(f["kind"] == "REFUND_NO_ORIGINAL" for f in d["flags"])
    assert client.get("/api/transactions/BL01/1").status_code == 404
    one = client.get("/api/transactions", params={"q": "101011", "store": "BL01"}).json()
    assert one["total"] == 1


def test_reconciliation_endpoint(client):
    r = client.get("/api/reconciliation", params={"store": "BL02", "date": "2026-10-03"}).json()
    assert r["status"] == "Mismatch" and any("gift card" in (x["explanation"] or "") for x in r["rows"])


def test_watcher_catches_up_ignores_tmp_and_is_idempotent(tmp_path, full_db):
    reset.reset_imported()
    out = tmp_path / "outbox"
    out.mkdir()
    for f in list(PKG.glob("TLOG_BL01_00000*"))[:4]:
        shutil.copy(f, out / f.name)
    (out / "TLOG_BL01_000999.xml.tmp").write_text("<half")      # half-written file must be ignored
    w = Watcher(outbox=out)
    first = w.scan_once()
    assert len(first) == 4 and all(r.status == "LOADED" for r in first)
    assert w.scan_once() == []                                   # nothing new
    w2 = Watcher(outbox=out)                                     # "restart": new process, same DB
    assert [r for r in w2.scan_once() if r.status != "ALREADY_SEEN"] == []
    shutil.copy(PKG / "TLOG_BL01_000011.xml", out / "TLOG_BL01_000011.xml")   # file arrives while running
    assert [r.status for r in w2.scan_once()] == ["LOADED"]
    assert all(p.exists() for p in out.iterdir())                # never deleted or renamed
