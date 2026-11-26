import json
from datetime import date
import pytest
from fastapi.testclient import TestClient
from app import db, lossprev
from app.ai import summarize as S
from app.ai.providers import ProviderError
from app.main import app


@pytest.fixture(scope="module")
def ready(full_db):
    db.migrate()


def ids(f, rule):
    return [x for x in f if x.rule == rule]


def test_staff_burst_is_detected_with_evidence_links(ready):
    f = lossprev.detect("BL01", date(2026, 10, 11))["findings"]
    v = ids(f, "VOID_CLUSTER")[0]
    assert v.staff_id == "204" and v.facts["voids"] == 16 and v.severity == "high" and len(v.transactions) == 16
    ns = ids(f, "NO_SALE_PATTERN")[0]
    assert ns.facts["no_sales"] == 8 and ns.facts["in_burst"] >= 3 and {t["seq"] for t in ns.transactions} >= {102375, 102467}
    assert len(ids(f, "CANCELLED_DROP")) == 2 and len(ids(f, "CANCELLED_SALES")) == 1
    assert f[0].severity == "high"                                         # ranked by score, highest first
    assert [x.score for x in f] == sorted((x.score for x in f), reverse=True)


def test_cash_shortage_orphan_and_double_refund(ready):
    f = lossprev.detect("BL02", date(2026, 10, 9))["findings"]
    c = ids(f, "CASH_VARIANCE")[0]
    assert c.facts["difference"] == "-20.00" and c.severity == "high"
    o = ids(lossprev.detect("BL01", date(2026, 10, 9))["findings"], "REFUND_NO_SALE")[0]
    assert o.facts["original_seq"] == 199731 and o.transactions[0]["seq"] == 101816
    first = lossprev.detect("BL02", date(2026, 10, 5))["findings"]
    assert not ids(first, "DOUBLE_REFUND")                                  # the first refund of a sale is not the problem
    second = ids(lossprev.detect("BL02", date(2026, 10, 7))["findings"], "DOUBLE_REFUND")
    assert second and second[0].facts["original_seq"] == 500640 and second[0].facts["other_refund_seq"] == 500706


def test_damaged_day_does_not_report_a_cash_variance(ready):
    d = lossprev.detect("BL02", date(2026, 10, 7))
    assert not ids(d["findings"], "CASH_VARIANCE") and d["incomplete"]      # missing data is not a cash loss


def test_unknown_register_and_inactive_account_findings(ready):
    assert len(ids(lossprev.detect("BL01", date(2026, 10, 8))["findings"], "UNKNOWN_DEVICE")) == 2
    assert ids(lossprev.detect("BL01", date(2026, 10, 7))["findings"], "ACCOUNT_NOT_ACTIVE")


def test_rules_summary_is_default_and_links_to_transactions(ready):
    s = lossprev.daily_summary("BL01", date(2026, 10, 11), refresh=True)
    assert s["generated_by"] == "rules" and s["statements"][0]["severity"] == "high"
    assert all(st["transactions"] for st in s["statements"])
    assert {l["seq"] for st in s["statements"] for l in st["transactions"]} >= {102375, 102467}


class Fake:
    provider = "fake"

    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def call(self, payload, feedback):
        self.calls.append(feedback)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def good(findings):
    return {"headline": "Staff 204 needs review on 10-11.",
            "statements": [{"finding_ids": [f.id for f in findings if f.staff_id == "204"], "text": "Staff 204 had 16 voided lines, 8 no-sales and 3 cancelled sales; this needs review."},
                           {"finding_ids": [f.id for f in findings if f.staff_id != "204"], "text": "Nothing else."}][:1 if all(f.staff_id == "204" for f in findings) else 2]}


def test_model_output_is_accepted_when_it_follows_the_rules(ready):
    f = lossprev.detect("BL01", date(2026, 10, 11))["findings"]
    out, by, why = S.summarize(f, Fake([good(f)]))
    assert by == "model:fake" and why is None and out["statements"][0]["text"].startswith("Staff 204")
    assert {l["seq"] for l in out["statements"][0]["transactions"]} >= {102375}         # links come from code


def test_invented_number_triggers_retry_then_fallback_to_rules(ready):
    f = lossprev.detect("BL01", date(2026, 10, 11))["findings"]
    bad = {"headline": "x", "statements": [{"finding_ids": [x.id for x in f], "text": "Staff 204 stole 500.00 across 99 voids."}]}
    fake = Fake([bad, bad])
    out, by, why = S.summarize(f, fake)
    assert by == "rules" and "numbers not in the findings" in why and len(fake.calls) == 2 and fake.calls[1]      # model was told why
    assert "16 voided lines" in out["statements"][0]["text"]                                                      # the code-written text is used


def test_unknown_id_and_uncovered_high_findings_are_rejected(ready):
    f = lossprev.detect("BL01", date(2026, 10, 11))["findings"]
    assert S.summarize(f, Fake([{"headline": "x", "statements": [{"finding_ids": ["nope"], "text": "a"}]}] * 2))[1] == "rules"
    partial = {"headline": "x", "statements": [{"finding_ids": [f[0].id], "text": "only the first one"}]}
    out, by, why = S.summarize(f, Fake([partial, partial]))
    assert by == "rules" and "not covered" in why


def test_schema_garbage_and_provider_errors_fall_back(ready):
    f = lossprev.detect("BL01", date(2026, 10, 11))["findings"]
    assert S.summarize(f, Fake([{"nonsense": 1}, {"nonsense": 1}]))[1] == "rules"
    out, by, why = S.summarize(f, Fake([ProviderError("HTTP 529")]))
    assert by == "rules" and "529" in why and out["statements"]


def test_api_and_cache(ready):
    with TestClient(app) as c:
        a = c.get("/api/lossprev", params={"store": "BL01", "date": "2026-10-11", "refresh": "true"}).json()
        b = c.get("/api/lossprev", params={"store": "BL01", "date": "2026-10-11"}).json()
        assert a["cached"] is False and b["cached"] is True and a["headline"] == b["headline"]
        assert len(b["findings"]) == 5


def test_cache_is_dropped_when_a_new_file_arrives_for_that_day(ready):
    lossprev.daily_summary("BL01", date(2026, 10, 11), refresh=True)
    assert lossprev.daily_summary("BL01", date(2026, 10, 11))["cached"] is True
    with db.tx() as c:
        c.execute("UPDATE import_files SET imported_at=now()+interval '1 minute' WHERE id=(SELECT MIN(id) FROM import_files WHERE store_id='BL01' AND business_date='2026-10-11')")
    assert lossprev.daily_summary("BL01", date(2026, 10, 11))["cached"] is False
