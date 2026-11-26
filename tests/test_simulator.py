import importlib.util
import threading
from pathlib import Path
import pytest
from app import db, reset
from app.watcher import Watcher

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT.parent / "data_package" / "outbox"
spec = importlib.util.spec_from_file_location("hub_sim", ROOT / "simulator" / "hub_sim.py")
hub_sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hub_sim)


def make_hub(tmp_path, day_seconds=0.0):
    return hub_sim.Hub(PKG, tmp_path / "out", tmp_path / "in", tmp_path / "state.json", tmp_path / "sim.log", day_seconds, True)


def send(hub, tmp_path, name, xml):
    p = hub.inbox / name
    p.write_text(xml)
    hub.process_change(p)


def cf(cid, items, store="BL01"):
    return f'<?xml version="1.0" encoding="UTF-8"?><ChangeFile changeId="{cid}" storeId="{store}" created="2026-10-15 06:00:00"><Items>{items}</Items></ChangeFile>'


def ack(hub, store, cid):
    import xml.etree.ElementTree as ET
    return ET.parse(hub.outbox / f"ACK_{store}_{cid}.xml").getroot()


def test_valid_update_is_applied_and_price_changes(tmp_path):
    h = make_hub(tmp_path)
    send(h, tmp_path, "a.xml", cf("CHG-1", '<Item action="update" code="200000001025" variant="000" price="4.60"/>'))
    assert ack(h, "BL01", "CHG-1").get("result") == "APPLIED"
    assert h.state["prices"]["BL01"]["items"]["200000001025|000"]["price"] == "4.60"
    assert (h.inbox / "processed" / "a.xml").exists() and not (h.inbox / "a.xml").exists()


@pytest.mark.parametrize("item,err", [
    ('<Item action="update" code="200000001025" price="4.60"/>', "E312"),
    ('<Item action="update" code="200000001025" variant="000" price="4.6"/>', "E318"),
    ('<Item action="update" code="200000001025" variant="000" price="0.00"/>', "E318"),
    ('<Item action="update" code="200000001025" variant="000" price="1000.00"/>', "E318"),
    ('<Item action="update" code="200000001025" variant="000" description="This description is far too long"/>', "E315"),
    ('<Item action="update" code="200000001025" variant="000" dept="77"/>', "E320"),
    ('<Item action="update" code="200000001025" variant="000" taxGroup="T9"/>', "E321"),
    ('<Item action="update" code="999999999999" variant="000" price="1.00"/>', "E330"),
    ('<Item action="add" code="200000001025" variant="000" description="X" dept="10" price="1.00" taxGroup="T1"/>', "E331"),
])
def test_item_level_errors(tmp_path, item, err):
    h = make_hub(tmp_path)
    send(h, tmp_path, "b.xml", cf("CHG-2", item))
    r = ack(h, "BL01", "CHG-2")
    assert r.get("result") == "REJECTED" and r.find("ItemResult").get("errorCode") == err


def test_partial_result_and_rest_of_file_still_applies(tmp_path):
    h = make_hub(tmp_path)
    send(h, tmp_path, "c.xml", cf("CHG-3", '<Item action="update" code="200000001025" variant="000" price="4.70"/><Item action="update" code="200000001025" price="4.70"/>'))
    assert ack(h, "BL01", "CHG-3").get("result") == "PARTIAL"
    assert h.state["prices"]["BL01"]["items"]["200000001025|000"]["price"] == "4.70"


@pytest.mark.parametrize("name,xml,code", [
    ("d.xml", cf("CHG-4", "", store="BL09"), "E301"),
    ("e.xml", '<ChangeFile changeId="CHG-5" storeId="BL01"><Items><Item action="update"', "E302"),
    ("f.xml", cf("CHG-6", '<Account id="BA-0001" creditLimit="900"/>'), "E410"),
])
def test_whole_file_rejections(tmp_path, name, xml, code):
    h = make_hub(tmp_path)
    send(h, tmp_path, name, xml)
    import xml.etree.ElementTree as ET
    rej = [p for p in h.outbox.glob("REJ_*.xml") if p.name.startswith("REJ_")]
    root = ET.parse(rej[0]).getroot()
    assert root.tag == "ChangeReject" and root.get("errorCode") == code


def test_same_change_id_is_never_applied_twice_even_after_restart(tmp_path):
    h = make_hub(tmp_path)
    send(h, tmp_path, "g.xml", cf("CHG-7", '<Item action="update" code="200000001025" variant="000" price="4.80"/>'))
    h2 = make_hub(tmp_path)                       # restart: state comes from disk
    send(h2, tmp_path, "g2.xml", cf("CHG-7", '<Item action="update" code="200000001025" variant="000" price="9.99"/>'))
    assert h2.state["prices"]["BL01"]["items"]["200000001025|000"]["price"] == "4.80"
    assert list(h2.outbox.glob("ACK_BL01_CHG-7-dup1.xml"))


def test_same_id_on_other_store_is_independent_and_sample_acks_are_preloaded(tmp_path):
    h = make_hub(tmp_path)
    assert {"CHG-20261008-0001", "CHG-20261008-0002"} <= set(h.state["applied"]["BL01"])   # APPLIED and PARTIAL sample ACKs
    assert "CHG-20261009-0001" not in h.state["applied"]["BL01"]    # a whole-file REJ does not consume the id
    send(h, tmp_path, "h.xml", cf("CHG-8", '<Item action="update" code="200000001025" variant="000" price="4.50"/>', "BL02"))
    send(h, tmp_path, "i.xml", cf("CHG-8", '<Item action="update" code="200000001025" variant="000" price="4.51"/>', "BL01"))
    assert ack(h, "BL02", "CHG-8").get("result") == ack(h, "BL01", "CHG-8").get("result") == "APPLIED"


def test_reemit_and_damage_commands(tmp_path):
    h = make_hub(tmp_path)
    h.emit(PKG / "TLOG_BL01_000001.xml", None)
    assert "TLOG_BL01_000001-1.xml" in h.reemit("TLOG_BL01_000001.xml")
    assert (h.outbox / "TLOG_BL01_000001-1.xml").read_bytes() == (PKG / "TLOG_BL01_000001.xml").read_bytes()
    assert "damaged" in h.damage("TLOG_BL01_000001.xml")
    assert len((h.outbox / "TLOG_BL01_000001-damaged.xml").read_bytes()) < (PKG / "TLOG_BL01_000001.xml").stat().st_size


def test_replay_resumes_after_simulator_restart(tmp_path):
    h = make_hub(tmp_path)
    for t, name, p in h.queue[:10]:
        h.emit(p, t)
    h2 = make_hub(tmp_path)
    assert len(h2.state["emitted"]) == 10
    h2.replay()                                    # day_seconds=0 -> immediate
    assert len(list(h2.outbox.iterdir())) == 287 and len(h2.state["emitted"]) == 287


def test_end_to_end_simulator_feeds_platform_including_catch_up(tmp_path, full_db):
    reset.reset_imported()
    h = make_hub(tmp_path)
    half = h.queue[:140]
    for t, name, p in half:
        h.emit(p, t)
    w = Watcher(outbox=h.outbox)
    w.scan_once()                                              # platform sees the first part
    with db.tx() as c:
        mid = c.execute("SELECT COUNT(*) n FROM import_files").fetchone()["n"]
    for t, name, p in h.queue[140:]:                           # platform is "stopped" while hub keeps writing
        h.emit(p, t)
    w2 = Watcher(outbox=h.outbox)                              # platform restarts and catches up
    w2.scan_once()
    with db.tx() as c:
        files = c.execute("SELECT COUNT(*) n FROM import_files").fetchone()["n"]
        txns = c.execute("SELECT COUNT(*) n FROM transactions").fetchone()["n"]
        dupes = c.execute("SELECT COUNT(*) n FROM (SELECT store_id,seq FROM transactions GROUP BY 1,2 HAVING COUNT(*)>1) x").fetchone()["n"]
    assert 0 < mid < 287 and files == 287 and txns == 5133 and dupes == 0
    from app import reconcile
    with db.tx() as c:
        day = c.execute("SELECT business_date d FROM import_files WHERE file_name='TLOG_BL01_000010.xml'").fetchone()["d"]
    status_before = reconcile.reconcile_eod("BL01", day)["status"]
    # live duplicate + damaged file injected at runtime
    h.reemit("TLOG_BL01_000010.xml")
    h.damage("TLOG_BL01_000010.xml")
    res = {r.file: r for r in w2.scan_once()}
    assert res["TLOG_BL01_000010-1.xml"].status == "DUPLICATE_FILE"
    assert res["TLOG_BL01_000010-damaged.xml"].status == "QUARANTINED"
    with db.tx() as c:
        assert c.execute("SELECT COUNT(*) n FROM transactions").fetchone()["n"] == 5133
    # a damaged COPY of a file that was already loaded loses nothing, so it must not turn the day into "Review required"
    assert reconcile.reconcile_eod("BL01", day)["status"] == status_before != "Review required"
