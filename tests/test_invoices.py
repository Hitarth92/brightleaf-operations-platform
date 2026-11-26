import json
from decimal import Decimal as D
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app import config, db, invoices, prices
from app.ai import providers
from app.ai.match import match_line
from app.ai.validate import validate, unit_cost
from app.main import app

INV = Path(__file__).resolve().parents[2] / "data_package" / "invoices"


def inv(lines, fees=(), discounts=(), subtotal=None, total="0.00"):
    return {"supplier": "S", "invoice_no": "1", "date": "2026-10-01", "lines": lines, "fees": list(fees), "discounts": list(discounts),
            "printed_subtotal": subtotal, "printed_total": total}


def L(cases="1", upc="12", cc="10.00", lt="10.00", code=None, desc="X"):
    return {"item_code": code, "description": desc, "cases": cases, "units_per_case": upc, "case_cost": cc, "line_total": lt}


def codes(i):
    return [x.code for x in validate(i) if x.severity == "ERROR"]


def test_validator_exact_arithmetic():
    assert codes(inv([L("3", "6", "25.20", "75.60")], subtotal="75.60", total="75.60")) == []
    assert "LINE_TOTAL" in codes(inv([L("3", "6", "25.20", "100.80")], subtotal="100.80", total="100.80"))
    assert unit_cost(D("86.00"), D("1000")) == D("0.0860")            # fractions of a cent are kept
    assert unit_cost(D("20.25"), D("9")) == D("2.2500")


def test_total_with_fees_and_signed_discounts():
    ok = inv([L(lt="100.00", cc="100.00")], fees=[{"name": "Delivery", "amount": "4.95"}], discounts=[{"name": "Promo", "amount": "-12.00"}], subtotal="100.00", total="92.95")
    assert codes(ok) == []
    bad = dict(ok, printed_total="104.95")                              # promo added instead of subtracted
    assert codes(bad) == ["INVOICE_TOTAL"]
    dep = inv([L(lt="10.00", cc="10.00")], fees=[{"name": "Container deposit 240 x 0.10", "amount": "25.00"}], subtotal="10.00", total="35.00")
    assert "FEE_MATH" in codes(dep)


def test_validator_flags_garbage_instead_of_crashing():
    assert "UNREADABLE_NUMBER" in codes(inv([L(cc="abc")]))
    assert "BAD_QUANTITY" in codes(inv([L(upc="0")]))
    assert "BAD_DATE" in codes(dict(inv([L()]), date="10/06/2026"))


@pytest.fixture(scope="module")
def items(full_db):
    with db.tx() as c:
        return c.execute("SELECT code,variant,description,price FROM items WHERE store_id='BL01' AND active").fetchall()


def test_matching_rules(items):
    assert match_line({"item_code": "049000000443", "description": "anything"}, items)["status"] == "exact"
    new = match_line({"item_code": "085612000778", "description": "Ginger Beer 12oz 24pk"}, items)
    assert new["status"] == "new" and "not in the price list" in new["reason"]          # printed but unknown code: never fuzzy-matched
    f = match_line({"item_code": None, "description": "GRK YOG PLN 32Z"}, items)
    assert f["status"] == "fuzzy" and f["description"] == "Greek Yogurt Plain 32oz" and f["confidence"] >= 0.8
    u = match_line({"item_code": None, "description": "WHL MILK 1/2G"}, items)
    assert u["status"] == "uncertain" and u["candidates"][0]["description"] == "Whole Milk Half Gallon" and len(u["candidates"]) == 3
    assert match_line({"item_code": None, "description": "Hot Cups 12 oz"}, items)["status"] == "new"   # only a size in common


# ------------------------------------------------------------- providers
def good_payload():
    return {"supplier": "S", "invoice_no": "9", "date": "2026-10-01", "terms": None, "bill_to": "Brightleaf Market - Riverside",
            "lines": [L(code="049000000443", cc="30.00", lt="30.00", upc="24")], "fees": [], "discounts": [], "printed_subtotal": "30.00", "printed_total": "30.00"}


def test_anthropic_request_shape_and_schema_retry():
    calls = []

    def transport(url, headers, body):
        calls.append(body)
        if len(calls) == 1:
            return {"content": [{"type": "tool_use", "name": "record_invoice", "input": {"supplier": "S"}}]}      # invalid: fields missing
        return {"content": [{"type": "tool_use", "name": "record_invoice", "input": good_payload()}]}
    p = providers.AnthropicProvider(key="test-key", transport=transport)
    ex, err = invoices.extract_with_retry(p, b"%PDF-fake", "application/pdf", "x.pdf")
    assert err is None and ex["invoice_no"] == "9" and len(calls) == 2
    b = calls[0]
    assert b["tool_choice"] == {"type": "tool", "name": "record_invoice"} and b["temperature"] == 0
    assert b["messages"][0]["content"][0]["type"] == "document"
    assert "rejected" in calls[1]["messages"][0]["content"][1]["text"]                  # the model is told what was wrong
    p2 = providers.AnthropicProvider(key="k", transport=transport)
    calls.clear()
    p2.extract(b"\xff\xd8jpeg", "image/jpeg", "p.jpg")
    assert calls[0]["messages"][0]["content"][0]["type"] == "image"


def test_invalid_output_twice_falls_back_to_manual():
    p = providers.AnthropicProvider(key="k", transport=lambda u, h, b: {"content": [{"type": "tool_use", "name": "record_invoice", "input": {"nonsense": 1}}]})
    ex, err = invoices.extract_with_retry(p, b"x", "application/pdf", "x.pdf")
    assert ex is None and "schema" in err


def test_missing_key_and_network_errors_are_reported_not_raised(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(providers.ProviderUnavailable):
        providers.AnthropicProvider()
    def boom(u, h, b):
        raise providers.ProviderError("HTTP 529: overloaded")
    ex, err = invoices.extract_with_retry(providers.AnthropicProvider(key="k", transport=boom), b"x", "application/pdf", "x.pdf")
    assert ex is None and "529" in err


def test_gemini_schema_is_flattened_and_reply_parsed():
    from app.ai.schema import JSON_SCHEMA
    s = providers._gemini_schema(JSON_SCHEMA)
    text = json.dumps(s)
    assert "$ref" not in text and "$defs" not in text and "anyOf" not in text
    p = providers.GeminiProvider(key="k", transport=lambda u, h, b: {"candidates": [{"content": {"parts": [{"text": json.dumps(good_payload())}]}}]})
    assert p.extract(b"x", "image/jpeg", "a.jpg")["invoice_no"] == "9"


# --------------------------------------------------------------- workflow
@pytest.fixture
def client(full_db, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "up")
    monkeypatch.setattr(config, "HUB_INBOX", tmp_path / "in")
    with db.tx() as c:
        c.execute("DELETE FROM invoice_drafts"); c.execute("DELETE FROM purchases"); c.execute("DELETE FROM change_requests")
    with TestClient(app) as c:
        yield c


def use(monkeypatch, name):
    monkeypatch.setattr(providers, "get_provider", lambda n=None: providers.FixtureProvider() if name == "fixture" else providers.LocalTextProvider())


def test_text_pdf_flow_review_edit_save_and_margins(client, monkeypatch):
    use(monkeypatch, "local")
    d = client.post("/api/invoices/from-sample", params={"name": "CascadeBeverage_CBC-55190.pdf"}).json()
    assert d["status"] == "DRAFT" and d["store_id"] == "BL02" and len(d["extraction"]["lines"]) == 10
    errs = [i for i in d["issues"] if i["severity"] == "ERROR"]
    assert [e["code"] for e in errs] == ["INVOICE_TOTAL"] and "10.00" in errs[0]["message"]
    new = [i for i in d["issues"] if i["code"] == "NEW_ITEM"]
    assert len(new) == 1 and "Ginger Beer" in new[0]["message"]
    # cannot save with an unresolved error ...
    assert client.post(f"/api/invoices/{d['id']}/save").status_code == 409
    # ... reviewer corrects the printed total and saves
    ex = d["extraction"]; ex["printed_total"] = "333.60"
    d2 = client.put(f"/api/invoices/{d['id']}", json={"store": "BL02", "extraction": ex}).json()
    assert [i for i in d2["issues"] if i["severity"] == "ERROR"] == []
    m = client.get(f"/api/invoices/{d['id']}/margins", params={"target": "0.4"}).json()
    cola = [x for x in m if x["code"] == "049000000443"][0]
    assert cola["unit_cost"] == "1.2500" and cola["current_price"] == "2.29" and D(cola["margin_pct"]) == D("45.4")
    assert D(cola["suggested_margin_pct"]) >= D("40") or not cola["needs_change"]
    saved = client.post(f"/api/invoices/{d['id']}/save").json()
    with db.tx() as c:
        p = c.execute("SELECT * FROM purchases WHERE id=%s", (saved["purchase_id"],)).fetchone()
        n = c.execute("SELECT COUNT(*) n FROM purchase_lines WHERE purchase_id=%s", (saved["purchase_id"],)).fetchone()["n"]
    assert p["total"] == D("333.60") and n == 10
    # the same invoice cannot be saved twice
    again = client.post("/api/invoices/from-sample", params={"name": "CascadeBeverage_CBC-55190.pdf"}).json()
    assert any(i["code"] == "DUPLICATE_INVOICE" for i in again["issues"])


def test_reviewer_can_correct_a_match_and_mark_new_items(client, monkeypatch):
    use(monkeypatch, "fixture")
    d = client.post("/api/invoices/from-sample", params={"name": "ValleyFreshDairy_VFD-7741.jpg"}).json()
    assert d["store_id"] == "BL01"
    ex = d["extraction"]
    ex["lines"][0]["match_choice"] = {"code": "070420000652", "variant": "000"}          # reviewer picks 2% milk for the first line
    ex["lines"][1]["match_choice"] = {"new": True}
    d2 = client.put(f"/api/invoices/{d['id']}", json={"store": "BL01", "extraction": ex}).json()
    assert d2["matches"][0]["status"] == "manual" and d2["matches"][0]["description"] == "2% Milk Half Gallon"
    assert d2["matches"][1]["status"] == "new"
    assert d2["matches"][2]["status"] in ("fuzzy", "uncertain")                           # untouched lines keep their automatic match


def test_handwritten_correction_is_flagged_and_savable_only_with_override(client, monkeypatch):
    use(monkeypatch, "fixture")
    d = client.post("/api/invoices/from-sample", params={"name": "GreenlineSupply_GHS-30418.jpg"}).json()
    e = [i for i in d["issues"] if i["code"] == "LINE_TOTAL"][0]
    assert "AA Batteries" in e["message"] and "3 rec'd" in e["message"] and e["expected"] == "75.60" and e["found"] == "100.80"
    assert client.post(f"/api/invoices/{d['id']}/save").status_code == 409
    r = client.post(f"/api/invoices/{d['id']}/save", params={"override": "true"}).json()
    assert r["overridden"] is True


def test_photo_without_vision_model_goes_to_manual_entry(client, monkeypatch):
    use(monkeypatch, "local")
    d = client.post("/api/invoices/from-sample", params={"name": "GreenlineSupply_GHS-30418.jpg"}).json()
    assert d["status"] == "NEEDS_MANUAL" and "vision" in d["error"] and d["extraction"]["lines"] == []


def test_suggested_prices_go_through_module4_as_a_draft(client, monkeypatch):
    use(monkeypatch, "fixture")
    d = client.post("/api/invoices/from-sample", params={"name": "PacificSnack_PSD-883201.pdf"}).json()
    ms = client.get(f"/api/invoices/{d['id']}/margins", params={"target": "0.7"}).json()
    need = [m for m in ms if m["needs_change"]]
    assert need and all(D(m["suggested_price"]) > D(m["current_price"]) and m["suggested_price"].endswith("9") for m in need)
    draft = client.post(f"/api/invoices/{d['id']}/price-drafts", json={"target": "0.7"}).json()
    assert draft["status"] == "DRAFT" and draft["store_id"] == "BL01" and draft["valid"] and len(draft["items"]) == len(need)
    assert client.post(f"/api/invoices/{d['id']}/price-drafts", json={"target": "0.01"}).status_code == 409


def test_upload_rejects_bad_files_and_path_tricks(client):
    assert client.post("/api/invoices/upload", files={"file": ("x.exe", b"abc")}).status_code == 400
    assert client.post("/api/invoices/from-sample", params={"name": "../../etc/passwd"}).status_code == 404
