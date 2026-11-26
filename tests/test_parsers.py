from decimal import Decimal
from pathlib import Path
import pytest
from app.money import ParseError, minor, money, q2, tax_for
from app.parsers import registry, tlog_v2

PKG = Path(__file__).resolve().parents[2] / "data_package" / "outbox"


def load(name):
    data = (PKG / name).read_bytes()
    kind, fmt = registry.sniff(data)
    return registry.parse(kind, fmt, data)


def test_money_exact_and_half_up():
    assert tax_for(Decimal("3.75"), Decimal("9.5")) == Decimal("0.36")   # 0.35625 -> 0.36
    assert tax_for(Decimal("0.05"), Decimal("9.5")) == Decimal("0.00")  # 0.00475
    assert q2(Decimal("-0.00")) == Decimal("0.00") and str(q2(Decimal("-0.001"))) == "0.00"
    assert minor(465) == Decimal("4.65")


def test_minor_rejects_garbage():
    with pytest.raises(ParseError):
        minor("4O5")     # letter O


def test_v2_and_v3_give_the_same_model():
    a, b = load("TLOG_BL01_000001.xml"), load("TLOG_BL01_000075.json")
    assert (a.fmt, b.fmt) == ("v2", "v3")
    assert a.txns[0].lines[0].dept_code == "11"
    assert all(l.dept_code.lstrip("0") == l.dept_code for t in b.txns for l in t.lines)   # "010" -> "10"
    assert isinstance(b.txns[0].lines[0].amount, Decimal)


def test_corrupt_amount_is_a_record_error_not_a_file_error():
    b = load("TLOG_BL01_000079.json")
    assert [r for r, _ in b.bad_records] == ["seq 102520"]
    assert len(b.txns) == b.record_count - 1


def test_truncated_xml_fails_then_salvages_closed_transactions():
    data = (PKG / "TLOG_BL02_000047.xml").read_bytes()
    with pytest.raises(ParseError):
        tlog_v2.parse(data)
    b = tlog_v2.salvage(data)
    assert b.truncated and 0 < len(b.txns) < b.record_count


def test_summary_v3_without_account_charges_is_ok():
    s = load("EOD_BL02_20261013.json")
    assert s.kind == "EOD" and s.account_charges == [] and s.departments["10"][2] > 0


def test_format_detected_from_content_not_extension():
    assert registry.sniff((PKG / "TLOG_BL01_000075.json").read_bytes()) == ("TLOG", "v3")
    assert registry.sniff((PKG / "REJ_BL01_CHG-20261009-0001.xml").read_bytes())[0] == "REJ"
