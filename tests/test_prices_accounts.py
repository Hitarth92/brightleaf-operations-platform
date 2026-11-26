import importlib.util
from datetime import date
from decimal import Decimal
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app import accounts, config, db, prices
from app.main import app
from app.watcher import Watcher

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT.parent / "data_package" / "outbox"
spec = importlib.util.spec_from_file_location("hub_sim", ROOT / "simulator" / "hub_sim.py")
hub_sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub_sim)
D = Decimal


def test_rounding_modes():
    assert prices.round_price(D("2.7195"), "end_in_9") == D("2.69")
    assert prices.round_price(D("2.7195"), "end_in_9_up") == D("2.79")
    assert prices.round_price(D("2.79"), "end_in_9_up") == D("2.79")
    assert prices.round_price(D("2.80"), "end_in_9_up") == D("2.89")
    assert prices.round_price(D("4.2475"), "cent") == D("4.25")
    assert prices.round_price(D("4.22"), "nickel") == D("4.20")


@pytest.fixture
def env(full_db, tmp_path, monkeypatch):
    inbox, outbox = tmp_path / "in", tmp_path / "out"
    monkeypatch.setattr(config, "HUB_INBOX", inbox)
    hub = hub_sim.Hub(PKG, outbox, inbox, tmp_path / "st.json", tmp_path / "log", 0.0, True)
    for t, n, p in hub.queue:                      # hub starts with its price lists
        if n.startswith("PRICELIST_"):
            hub.emit(p, t)
    with db.tx() as c:                             # clear any change history from earlier tests
        c.execute("DELETE FROM change_requests")
    return hub, Watcher(outbox=outbox), inbox


def hub_cycle(hub, watcher, inbox):
    for p in sorted(inbox.glob("*.xml")):
        hub.process_change(p)
    watcher.scan_once()


def test_price_list_imported_per_store(full_db):
    r = prices.list_items(store="BL01")
    assert r["total"] == 88 and len(prices.departments()) == 14
    a = {x["store_id"]: x["price"] for x in prices.list_items(q="Sourdough")["rows"]}
    assert a == {"BL01": D("5.49"), "BL02": D("5.99")}
    assert all(x["dept_code"] == "20" for x in prices.list_items(store="BL01", dept="20")["rows"])
    assert prices.list_items(store="BL01", age=21)["total"] >= 1


def test_bulk_preview_shows_old_and_new_and_saves_nothing(env):
    prev = prices.preview_bulk(["BL01", "BL02"], dept="20", pct=D("5"), rounding="end_in_9_up")
    assert prev["BL01"] and all(i["new_price"] > i["old_price"] and str(i["new_price"]).endswith("9") for i in prev["BL01"])
    assert prices.list_changes() == []


def test_full_loop_bulk_send_reject_fix_resend(env):
    hub, w, inbox = env
    # 1. bulk +5% on snacks for one store -> draft, valid
    d = prices.create_draft("BL01", prices.preview_bulk(["BL01"], dept="20", pct=D("5"), rounding="end_in_9_up")["BL01"], "snacks +5%")
    assert d["status"] == "DRAFT" and d["valid"]
    n = len(d["items"])
    sent = prices.send_change(d["id"])
    assert sent["status"] == "PENDING" and (inbox / sent["file_name"]).exists()
    text = (inbox / sent["file_name"]).read_text()
    assert text.count("<Item ") == n and 'storeId="BL01"' in text and 'variant="' in text and not list(inbox.glob("*.tmp"))
    # the same draft can never be sent twice
    again = prices.send_change(d["id"])
    assert again["sent"] is False and len(list(inbox.glob("*.xml"))) == 1
    hub_cycle(hub, w, inbox)
    done = prices.get_change(d["id"])
    assert done["status"] == "APPLIED" and all(i["status"] == "APPLIED" for i in done["items"])
    first = done["items"][0]
    assert prices.list_items(store="BL01", q=first["code"])["rows"][0]["price"] == first["new_price"]    # local copy mirrors the hub
    # 2. a change with a bad description is rejected by the hub (forced past our pre-check)
    item = prices.list_items(store="BL01", dept="11")["rows"][0]
    bad = prices.create_draft("BL01", [{"action": "update", "code": item["code"], "variant": item["variant"], "new_price": item["price"] + D("0.10"),
                                         "description": "This description is far too long to fit"}])
    assert not bad["valid"] and bad["items"][0]["issues"][0]["code"] == "E315"
    with pytest.raises(ValueError):
        prices.send_change(bad["id"])
    prices.send_change(bad["id"], force=True)
    hub_cycle(hub, w, inbox)
    rej = prices.get_change(bad["id"])
    assert rej["status"] == "REJECTED" and rej["items"][0]["error_code"] == "E315" and "24" in rej["items"][0]["message"]
    # 3. fix and re-send as a new change
    fix = prices.resend_rejected(bad["id"])
    assert fix["supersedes_id"] == bad["id"] and fix["change_id"] != bad["change_id"]
    prices.edit_item(fix["id"], fix["items"][0]["id"], {"description": "Short description"})
    assert prices.get_change(fix["id"])["valid"]
    prices.send_change(fix["id"])
    hub_cycle(hub, w, inbox)
    assert prices.get_change(fix["id"])["status"] == "APPLIED"
    # 4. re-reading the same ACK files changes nothing
    w2 = Watcher(outbox=hub.outbox)
    w2.scan_once()
    assert prices.get_change(d["id"])["status"] == "APPLIED"


def test_crash_between_claim_and_write_is_recovered_without_double_send(env):
    hub, w, inbox = env
    item = prices.list_items(store="BL02", dept="20")["rows"][0]
    d = prices.create_draft("BL02", [{"action": "update", "code": item["code"], "variant": item["variant"], "new_price": D("9.99")}])
    with db.tx() as c:
        c.execute("UPDATE change_requests SET status='SENDING' WHERE id=%s", (d["id"],))    # simulated crash after the claim
    assert prices.send_change(d["id"])["sent"] is False                                       # nobody else can claim it
    assert prices.recover_sending() == 1                                                      # restart finishes the job
    assert prices.recover_sending() == 0
    assert prices.get_change(d["id"])["status"] == "PENDING" and len(list(inbox.glob("*.xml"))) == 1


def test_change_ids_are_unique_per_store_and_persisted(env):
    ids = [prices.create_draft("BL01", [{"action": "update", "code": "200000001025", "variant": "000", "new_price": D("4.50")}])["change_id"] for _ in range(3)]
    assert len(set(ids)) == 3 and all(i.startswith("CHG-") for i in ids)


def test_api_validation_blocks_bad_price_and_unknown_item(full_db):
    with TestClient(app) as c:
        r = c.post("/api/changes", json={"store": "BL01", "items": [{"code": "200000001025", "variant": "000", "new_price": "0.00"},
                                                                 {"code": "999", "variant": "000", "new_price": "1.00"}]}).json()
        codes = [i["issues"][0]["code"] for i in r["items"]]
        assert codes == ["E318", "E330"] and r["valid"] is False
        assert c.post(f"/api/changes/{r['id']}/send").status_code == 409
        three = c.post("/api/changes", json={"store": "BL01", "items": [{"code": "200000001025", "variant": "000", "new_price": "4.555"}]})
        assert three.status_code == 400 and "decimal" in three.json()["detail"]      # never rounded silently


def test_accounts_are_read_only_for_the_hub_and_flag_problems(full_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HUB_INBOX", tmp_path / "in")
    accs = {a["account_id"]: a for a in accounts.list_accounts()}
    assert accs["BA-0999"]["is_known"] is False and accs["BA-0999"]["warnings"]
    assert any("SUSPENDED" in w for w in accs["BA-0006"]["warnings"])
    assert accs["BA-0003"]["over_limit"] is True
    s = accounts.statement("BA-0003", "2026-10")
    assert s["opening_balance"] == D("0.00") and s["closing_balance"] == s["total_charges"] == accs["BA-0003"]["charges"]
    assert any("No payments" in n for n in s["notes"]) and s["due_date"] == date(2026, 10, 31) + __import__("datetime").timedelta(days=15)
    with TestClient(app) as c:
        assert c.post("/api/accounts/BA-0999/payments", json={"paid_on": "2026-10-20", "amount": "10.00"}).status_code == 409
        assert c.post("/api/accounts/BA-0003/payments", json={"paid_on": "2026-10-20", "amount": "100.00", "reference": "chq 1"}).status_code == 200
        st = c.get("/api/accounts/BA-0003/statement", params={"month": "2026-10"}).json()
        assert D(st["closing_balance"]) == s["closing_balance"] - D("100.00")
        assert "Closing balance" in c.get("/api/accounts/BA-0003/statement", params={"month": "2026-10", "format": "html"}).text
    assert not (tmp_path / "in").exists() or not list((tmp_path / "in").iterdir())      # nothing was written for the hub
    with db.tx() as c:
        c.execute("DELETE FROM account_payments")


def test_summary_only_charge_is_not_double_counted(full_db):
    ch = accounts.charges_for("BA-0003")
    keys = [(c["store_id"], c["seq"]) for c in ch]
    assert len(keys) == len(set(keys))
    assert any(c["has_tender"] is False for c in accounts.charges_for("BA-0003"))          # seq 102515 exists only in the hub summary
