"""Login and roles, ask-your-stores (5B), monthly margin, CSV export, new-item suggestions."""
import csv
import io
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import ask, auth, config, db
from app.main import app


@pytest.fixture(scope="module")
def client(full_db):
    with TestClient(app) as c:
        yield c


# ------------------------------------------------------------------ auth
@pytest.fixture()
def secured(client, monkeypatch):
    monkeypatch.setattr(config, "AUTH_ENABLED", True)
    auth.create_user("t_owner", "owner", [], "owner-pass-1")
    auth.create_user("t_mgr1", "manager", ["BL01"], "manager-pass-1")
    auth.create_user("t_staff2", "staff", ["BL02"], "staff-pass-12")
    yield client
    client.cookies.clear()
    with db.tx() as c:
        c.execute("DELETE FROM app_users WHERE username LIKE 't\\_%'")


def login(c, u, p):
    c.cookies.clear()
    return c.post("/api/auth/login", json={"username": u, "password": p})


def test_password_hash_is_salted_and_verifies():
    a, b = auth.hash_password("correct horse"), auth.hash_password("correct horse")
    assert a != b and a.startswith("scrypt$") and "correct horse" not in a
    assert auth.verify_password("correct horse", a) and not auth.verify_password("wrong", a) and not auth.verify_password("x", "garbage")


def test_login_required_and_wrong_password_rejected(secured):
    secured.cookies.clear()
    assert secured.get("/api/dashboard", params={"store": "BL01", "date": "2026-10-05"}).status_code == 401
    assert secured.get("/api/health").status_code == 200                      # health stays open
    assert login(secured, "t_owner", "nope").status_code == 401
    assert login(secured, "nobody", "nope").status_code == 401
    r = login(secured, "t_owner", "owner-pass-1")
    assert r.status_code == 200 and r.json()["role"] == "owner" and "httponly" in r.headers["set-cookie"].lower()
    assert "owner-pass-1" not in r.text


def test_session_token_is_not_stored_in_clear(secured):
    login(secured, "t_owner", "owner-pass-1")
    token = secured.cookies.get(auth.COOKIE)
    with db.tx() as c:
        stored = [r["token_hash"] for r in c.execute("SELECT token_hash FROM app_sessions")]
    assert token and token not in stored and len(stored[0]) == 64


def test_staff_is_read_only_and_limited_to_own_store(secured):
    login(secured, "t_staff2", "staff-pass-12")
    ok = secured.get("/api/dashboard", params={"store": "BL02", "date": "2026-10-05"})
    assert ok.status_code == 200
    assert secured.get("/api/dashboard", params={"store": "BL01", "date": "2026-10-05"}).status_code == 403
    assert secured.get("/api/transactions/BL01/101816").status_code == 403
    assert secured.get("/api/transactions/BL02/500001").status_code in (200, 404)
    t = secured.get("/api/transactions", params={"limit": 3}).json()                      # no store asked: pinned to their store
    assert t["rows"] and {x["store_id"] for x in t["rows"]} == {"BL02"}
    assert secured.get("/api/stores").json() == [{"store_id": "BL02", "name": secured.get("/api/stores").json()[0]["name"]}]
    assert secured.post("/api/changes", json={"store": "BL02", "items": []}).status_code == 403      # staff cannot write
    assert secured.get("/api/accounts").status_code == 403
    assert secured.get("/api/invoices").status_code == 403
    assert secured.get("/api/users").status_code == 403


def test_manager_can_change_own_store_only_and_not_see_accounts(secured):
    login(secured, "t_mgr1", "manager-pass-1")
    assert secured.get("/api/items", params={"store": "BL01", "limit": 1}).status_code == 200
    assert secured.get("/api/items", params={"store": "BL02", "limit": 1}).status_code == 403
    assert secured.post("/api/changes", json={"store": "BL02", "items": [{"code": "x", "new_price": "1.00"}]}).status_code == 403
    assert secured.post("/api/changes/bulk/preview", json={"stores": ["BL01", "BL02"], "dept": "20", "pct": "5"}).status_code == 403
    assert secured.post("/api/changes/bulk/preview", json={"stores": ["BL01"], "dept": "20", "pct": "5"}).status_code == 200
    assert secured.get("/api/accounts").status_code == 403                          # owner only
    assert secured.get("/api/export/reconciliation.csv", params={"store": "BL02", "date": "2026-10-03"}).status_code == 403
    assert secured.get("/api/export/reconciliation.csv", params={"store": "BL01", "date": "2026-10-04"}).status_code == 200


def test_owner_sees_everything_and_can_manage_users(secured):
    login(secured, "t_owner", "owner-pass-1")
    assert secured.get("/api/dashboard", params={"store": "BL01", "date": "2026-10-05"}).status_code == 200
    assert secured.get("/api/dashboard", params={"store": "BL02", "date": "2026-10-05"}).status_code == 200
    assert secured.get("/api/accounts").status_code == 200
    assert {u["username"] for u in secured.get("/api/users").json()} >= {"t_owner", "t_mgr1"}
    assert "password_hash" not in secured.get("/api/users").text
    assert secured.post("/api/users", json={"username": "t_new", "role": "staff", "stores": ["BL01"], "password": "short"}).status_code == 400
    assert secured.post("/api/users", json={"username": "t_new", "role": "staff", "stores": ["BL01"], "password": "long-enough-1"}).status_code == 200
    secured.post("/api/auth/logout")
    assert secured.get("/api/accounts").status_code == 401


def test_login_is_off_by_default(client):
    assert client.get("/api/auth/me").json()["auth_enabled"] is False


# ------------------------------------------------------------------ ask your stores (5B)
def test_ask_bakery_week_over_week_matches_independent_sum(client):
    r = ask.ask("How did bakery sales do this week compared with last week?")
    assert r["answered"] and r["tool"] == "compare_periods" and r["params"]["dept"] == "12"
    with db.tx() as c:
        def bakery(a, b):
            return c.execute("""SELECT COALESCE(SUM(l.amount),0) s FROM transaction_lines l JOIN transactions t USING (store_id,seq)
                WHERE t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND') AND NOT l.is_void AND l.dept_code='12' AND t.business_date BETWEEN %s AND %s""", (a, b)).fetchone()["s"]
        this_w, last_w = bakery("2026-10-08", "2026-10-14"), bakery("2026-10-01", "2026-10-07")
    vals = {x["period"]: Decimal(x["value"]) for x in r["rows"]}
    assert vals == {"A": this_w, "B": last_w}
    assert f"${this_w:,.2f}" in r["answer"] and f"${last_w:,.2f}" in r["answer"]
    assert "SELECT" in r["query"]["sql"] and r["query"]["params"]["dept"] == "12"        # the query used is returned


def test_ask_most_voids_in_october_matches_events_table(client):
    r = ask.ask("Which staff member had the most voids in October?")
    assert r["answered"] and r["tool"] == "events_by_staff" and r["params"]["event"] == "VOID_LINE"
    with db.tx() as c:
        top = c.execute("SELECT store_id,staff_id,COUNT(*) n FROM events WHERE event_type='VOID_LINE' GROUP BY 1,2 ORDER BY 3 DESC LIMIT 1").fetchone()
    assert r["rows"][0]["staff_id"] == top["staff_id"] and r["rows"][0]["events"] == top["n"] and str(top["n"]) in r["answer"]


def test_ask_declines_what_the_data_cannot_answer(client):
    for q in ["What is the weather in Riverside?", "Which supplier is the cheapest?", ""]:
        r = ask.ask(q)
        assert r["answered"] is False and r["supported"] and "rows" not in r


def test_ask_respects_store_access(client):
    r = ask.ask("sales by department", allowed_stores=["BL02"])
    assert r["answered"] and r["query"]["params"]["stores"] == ["BL02"]
    denied = ask.ask("sales at riverside", allowed_stores=["BL02"])
    assert denied["answered"] is False and "access" in denied["answer"]


def test_model_plan_is_validated_and_never_runs_sql(client):
    class Evil:
        name = "model:fake"
        def plan(self, q, x):
            return "events_by_staff", {"event": "VOID_LINE'; DROP TABLE transactions;--", "date_from": "2026-10-01", "date_to": "2026-10-31"}
    r = ask.ask("most voids in October", planner=Evil())
    assert r["answered"] and r["planner"] == "rules" and "could not be used" in r["fallback_note"]     # invalid plan rejected, rules used
    class Sql:
        name = "model:fake"
        def plan(self, q, x):
            return "run_sql", {"sql": "DROP TABLE transactions"}
    assert ask.ask("most voids in October", planner=Sql())["planner"] == "rules"
    class Extra:
        name = "model:fake"
        def plan(self, q, x):
            return "daily_sales", {"date_from": "2026-10-01", "date_to": "2026-10-02", "where": "1=1"}
    assert ask.ask("daily sales", planner=Extra())["planner"] == "rules"                            # unknown parameters are refused
    with db.tx() as c:
        assert c.execute("SELECT COUNT(*) n FROM transactions").fetchone()["n"] > 0


def test_model_planner_parses_provider_reply(client):
    seen = {}
    def transport(url, headers, body):
        seen["body"] = body
        return {"content": [{"type": "text", "text": '{"tool": "daily_sales", "args": {"store": "BL01", "date_from": "2026-10-01", "date_to": "2026-10-03"}}'}]}
    planner = ask.LLMPlanner("anthropic", "k", "m", transport=transport)
    r = ask.ask("how are sales at riverside in the first days?", planner=planner)
    assert r["planner"] == "model:anthropic" and r["tool"] == "daily_sales" and len(r["rows"]) == 3
    assert "DROP TABLE" not in str(seen["body"]) and "never write SQL" in seen["body"]["messages"][0]["content"]       # prompt says: never write SQL


def test_ask_api_endpoint(client):
    r = client.post("/api/ask", json={"question": "payments by tender in October"}).json()
    assert r["answered"] and r["tool"] == "tender_totals" and r["columns"] == ["tender_type", "payments", "amount"]


# ------------------------------------------------------------------ monthly margin
def _seed_purchase(store, code, variant, unit_cost, invoice="TEST-MARGIN-1"):
    with db.tx() as c:
        c.execute("DELETE FROM purchases WHERE invoice_no=%s", (invoice,))
        p = c.execute("""INSERT INTO purchases(store_id,supplier,invoice_no,invoice_date,total) VALUES (%s,'Test Supplier',%s,'2026-09-30',0) RETURNING id""", (store, invoice)).fetchone()
        c.execute("INSERT INTO purchase_lines(purchase_id,line_no,item_code,variant,description,unit_cost) VALUES (%s,1,%s,%s,'x',%s)", (p["id"], code, variant, unit_cost))


def test_monthly_margin_uses_invoice_costs_and_reports_coverage(client):
    from app import margins
    with db.tx() as c:
        it = c.execute("""SELECT l.item_code, COALESCE(l.variant,'000') v, l.dept_code, SUM(l.qty) q, SUM(l.amount) a FROM transaction_lines l JOIN transactions t USING (store_id,seq)
            WHERE t.store_id='BL01' AND t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND') AND NOT l.is_void AND l.item_code IS NOT NULL AND t.business_date BETWEEN '2026-10-01' AND '2026-10-31'
            GROUP BY 1,2,3 ORDER BY 5 DESC LIMIT 1""").fetchone()
    try:
        _seed_purchase("BL01", it["item_code"], it["v"], "1.2500")
        r = margins.monthly("2026-10", "BL01")
        d = next(x for x in r["departments"] if x["dept_code"] == it["dept_code"])
        assert d["costed_sales"] == it["a"] and d["cogs"] == (it["q"] * Decimal("1.25")).quantize(Decimal("0.01"))
        assert d["gross_margin"] == d["costed_sales"] - d["cogs"] and Decimal(d["coverage_pct"]) < 100          # only one item is costed
        other = [x for x in r["departments"] if x["dept_code"] != it["dept_code"]]
        assert all(x["costed_sales"] == 0 and x["margin_pct"] is None for x in other)                               # nothing is guessed
        assert r["total"]["sales"] == sum((x["sales"] for x in r["departments"]), Decimal("0"))
    finally:
        with db.tx() as c:
            c.execute("DELETE FROM purchases WHERE invoice_no='TEST-MARGIN-1'")


def test_monthly_margin_rejects_bad_month(client):
    assert client.get("/api/margins/monthly", params={"month": "2026-13"}).status_code == 400
    assert client.get("/api/margins/monthly", params={"month": "nonsense"}).status_code == 400
    assert client.get("/api/margins/monthly", params={"month": "2026-10"}).status_code == 200


# ------------------------------------------------------------------ CSV export
def test_csv_export_matches_reconciliation(client):
    r = client.get("/api/export/reconciliation.csv", params={"store": "BL02", "date": "2026-10-03"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][1:4] == ["BL02", "2026-10-03", "Mismatch"]
    api = client.get("/api/reconciliation", params={"store": "BL02", "date": "2026-10-03"}).json()
    start = next(i for i, x in enumerate(rows) if x and x[0] == "Section")
    body = [x for x in rows[start + 1:] if x and x[0] not in ("",)]
    net = next(x for x in body if x[0] == "Totals" and x[1] == "net sales")
    ref = next(x for x in api["rows"] if x["section"] == "Totals" and x["key"] == "net sales")
    assert net[2:5] == [ref["computed"], ref["reported"], ref["diff"]] and net[5] == "Mismatch" and "gift card" in net[6].lower()


def test_csv_cells_cannot_become_formulas():
    from app.exports import safe
    assert safe("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")" and safe("@SUM(A1)").startswith("'") and safe("-5.00") == "-5.00" and safe("-cmd|' /C calc'!A0").startswith("'")


# ------------------------------------------------------------------ new-item suggestions
def test_new_item_suggestion_text_and_draft(client):
    from app.ai.newitem import short_description, suggest
    from app import prices
    assert len(short_description("Organic Ginger Beer 12oz Glass Bottle 24 Pack Case")) <= 24
    assert short_description("GINGER BEER 12OZ") == "Ginger Beer 12oz"
    items = [{"code": "1", "variant": "000", "description": "Cola 12oz", "dept_code": "11", "tax_group": "T1", "price": Decimal("1.99")},
             {"code": "2", "variant": "000", "description": "Root Beer 12oz", "dept_code": "11", "tax_group": "T1", "price": Decimal("1.99")},
             {"code": "3", "variant": "000", "description": "Plain Bagel", "dept_code": "12", "tax_group": "T0", "price": Decimal("1.50")}]
    s = suggest({"item_code": "085612000778", "description": "GINGER BEER 12OZ"}, "1.1000", items, {"11": "T1"}, Decimal("0.35"), prices.round_price)
    assert s["dept_code"] == "11" and s["tax_group"] == "T1" and s["can_add"] and s["price"] == "1.69" and s["basis"]
    nocode = suggest({"item_code": None, "description": "GINGER BEER"}, "1.10", items, {}, Decimal("0.35"), prices.round_price)
    assert nocode["can_add"] is False and any("item code" in m for m in nocode["missing"])


def test_new_item_flow_from_invoice_creates_valid_add_draft(client):
    r = client.post("/api/invoices/from-sample", params={"name": "CascadeBeverage_CBC-55190.pdf"}).json()
    did = r["id"]
    sug = client.get(f"/api/invoices/{did}/new-items").json()
    ginger = next(x for x in sug if "ginger" in x["invoice_description"].lower())
    assert ginger["can_add"] and ginger["dept_code"] and len(ginger["description"]) <= 24
    d = client.post(f"/api/invoices/{did}/new-item-drafts", json={"items": [{k: ginger[k] for k in ("item_code", "variant", "description", "dept_code", "tax_group", "price", "unit", "containers", "min_age")}]}).json()
    assert d["status"] == "DRAFT" and d["items"][0]["action"] == "add" and d["valid"] is True and d["items"][0]["issues"] == []
