"""Integration tests: need the brightleaf database from .env. They use the real data package."""
import glob
from decimal import Decimal
from pathlib import Path
import pytest
from app import db, reconcile, reset
from app.importer import Importer

PKG = Path(__file__).resolve().parents[2] / "data_package" / "outbox"


@pytest.fixture(scope="module")
def loaded():
    db.migrate()
    reset.reset_imported()
    im = Importer()
    first = [im.import_path(Path(f)) for f in sorted(glob.glob(str(PKG / "*")))]
    yield im, first


def q(sql, *a):
    with db.tx() as c:
        return c.execute(sql, a).fetchall()


def test_duplicate_file_and_overlap_create_no_duplicates(loaded):
    _, first = loaded
    assert any(r.status == "DUPLICATE_FILE" and r.duplicates == 28 for r in first)
    assert q("SELECT COUNT(*) n, COUNT(DISTINCT (store_id,seq)) u FROM transactions")[0]["n"] == q("SELECT COUNT(DISTINCT (store_id,seq)) u FROM transactions")[0]["u"]


def test_second_pass_changes_nothing(loaded):
    im, _ = loaded
    before = q("SELECT COUNT(*) n FROM transactions")[0]["n"], q("SELECT COUNT(*) n FROM import_files")[0]["n"]
    again = [im.import_path(Path(f)) for f in sorted(glob.glob(str(PKG / "*")))]
    assert {r.status for r in again} == {"ALREADY_SEEN"}
    assert (q("SELECT COUNT(*) n FROM transactions")[0]["n"], q("SELECT COUNT(*) n FROM import_files")[0]["n"]) == before


def test_damaged_files_are_quarantined_and_import_continues(loaded):
    names = {r["file_name"] for r in q("SELECT file_name FROM quarantine")}
    assert "TLOG_BL02_000047.xml" in names
    assert q("SELECT COUNT(*) n FROM import_files")[0]["n"] == 287


def test_unknown_references_are_kept_and_flagged(loaded):
    kinds = {r["kind"] for r in q("SELECT DISTINCT kind FROM import_flags")}
    assert {"UNKNOWN_DEVICE", "UNKNOWN_DEPT", "UNKNOWN_ITEM", "UNKNOWN_ACCOUNT", "REFUND_NO_ORIGINAL", "NO_TENDER"} <= kinds
    assert q("SELECT 1 FROM transaction_lines WHERE dept_code='77'")


def test_late_file_is_attributed_by_business_date_not_file_time(loaded):
    r = q("SELECT business_date, hub_created_at FROM import_files WHERE file_name='TLOG_BL01_000035.xml'")[0]
    assert str(r["business_date"]) == "2026-10-05" and r["hub_created_at"].day == 6


def test_sample_day_matches_hub_exactly(loaded):
    x = reconcile.reconcile_eod("BL01", __import__("datetime").date(2026, 10, 5))
    assert x["status"] == "Matched"


def test_expected_problem_days(loaded):
    cal = {(r["store"], r["date"]): r["status"] for r in reconcile.status_calendar()}
    assert cal[("BL01", "2026-10-06")] == "Mismatch"      # voided line counted by the hub
    assert cal[("BL02", "2026-10-03")] == "Mismatch"      # gift card load booked as a sale
    assert cal[("BL01", "2026-10-04")] == "Mismatch"      # hub grand total inconsistent with itself
    assert cal[("BL02", "2026-10-07")] == "Review required"
    assert cal[("BL01", "2026-10-12")] == "Review required"
    assert sum(1 for v in cal.values() if v == "Matched") == 22


def test_cash_short_is_reported_not_explained_away(loaded):
    x = reconcile.reconcile_eod("BL02", __import__("datetime").date(2026, 10, 9))
    sh = [s for s in x["shifts"] if s["shift"] == 2][0]
    assert Decimal(sh["difference"]) == Decimal("-20.00") and sh["status"] == "Mismatch"


def test_tax_is_recomputed_per_transaction_and_every_file_agrees(loaded):
    kinds = {r["kind"] for r in q("SELECT DISTINCT kind FROM import_flags")}
    assert "TAX_MISMATCH" not in kinds and "UNKNOWN_TAX_GROUP" not in kinds      # the data's tax is right: no false alarms
    from app.importer import check_tax
    from app.parsers import tlog_v2
    from decimal import Decimal
    b = tlog_v2.parse((PKG / "TLOG_BL01_000001.xml").read_bytes())
    assert all(check_tax(x) == [] for x in b.txns)                                # every real transaction is clean
    t = b.txns[0]
    t.taxes[0].tax += Decimal("0.01")                                             # tamper: one cent of tax wrong
    assert [k for k, _ in check_tax(t)] == ["TAX_MISMATCH"]
    t.taxes[0].tax -= Decimal("0.01"); t.lines[0].is_void = True                  # a voided line must drop out of the taxable base
    assert [k for k, _ in check_tax(t)] == ["TAX_MISMATCH"]
