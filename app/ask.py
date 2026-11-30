"""Module 5B: ask your stores in plain English.

The model never sees the database and never writes SQL. It only CHOOSES one of a fixed set of query tools and fills in their
parameters; the parameters are validated (types, enums, date ranges, known stores and departments, row limits) and the tool runs its own
fixed, parameterised SQL. Every figure in the answer comes from that query result: the answer sentence is written by code from the
rows, and the query and the result table are returned with it so the owner can check them.

Planner: a language model (Anthropic or Gemini) when a key is configured, otherwise a deterministic rule-based planner, so the feature
works offline and in the tests. A question the tools cannot answer is declined with the list of what can be asked.

"Today" is the last business date in the data (the data package ends on 2026-10-14), so "this week" means the 7 days up to it."""
from __future__ import annotations
import json
import os
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import config, db

EVENTS = {"VOID_LINE": "voided lines", "REFUND": "refunds", "NO_SALE": "no-sales", "CANCELLED": "cancelled sales",
          "CASH_DROP": "cash drops", "CASH_DROP_CANCELLED": "cancelled cash drops"}
Z = Decimal("0.00")


class Unanswerable(Exception):
    pass


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")
    store: Optional[str] = None
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def _range(self):
        if self.date_from > self.date_to:
            raise ValueError("date_from is after date_to")
        if (self.date_to - self.date_from).days > 400:
            raise ValueError("date range too long")
        return self


class SalesByDepartment(_Base):
    dept: Optional[str] = Field(None, description="department code or name; omit for all departments")


class ComparePeriods(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric: Literal["department_sales", "total_sales", "transactions"]
    dept: Optional[str] = None
    store: Optional[str] = None
    a_from: date
    a_to: date
    b_from: date
    b_to: date


class EventsByStaff(_Base):
    event: Literal["VOID_LINE", "REFUND", "NO_SALE", "CANCELLED", "CASH_DROP", "CASH_DROP_CANCELLED"]
    limit: int = Field(10, ge=1, le=50)


class DailySales(_Base):
    pass


class TopItems(_Base):
    by: Literal["qty", "sales"] = "sales"
    dept: Optional[str] = None
    limit: int = Field(10, ge=1, le=50)


class TenderTotals(_Base):
    pass


# --------------------------------------------------------------------------------------------- tools
class Ctx:
    """Validated context: which stores the asker may see, and the known departments."""
    def __init__(self, allowed_stores: list[str] | None):
        with db.tx() as c:
            self.all_stores = [r["store_id"] for r in c.execute("SELECT store_id FROM stores ORDER BY 1")]
            self.depts = {r["code"]: r["name"] for r in c.execute("SELECT code,name FROM departments WHERE is_known")}
            r = c.execute("SELECT MIN(business_date) lo, MAX(business_date) hi FROM transactions").fetchone()
        self.lo, self.hi = r["lo"], r["hi"]
        self.visible = [s for s in self.all_stores if allowed_stores is None or s in allowed_stores]

    def stores(self, store: str | None) -> list[str]:
        if store is None:
            return self.visible
        if store not in self.all_stores:
            raise ValueError(f"unknown store {store}")
        if store not in self.visible:
            raise PermissionError("you do not have access to this store")
        return [store]

    def dept_code(self, d: str | None) -> str | None:
        if d is None:
            return None
        if d in self.depts:
            return d
        hit = [c for c, n in self.depts.items() if d.strip().lower() == n.lower()]
        if not hit:
            raise ValueError(f"unknown department '{d}'")
        return hit[0]


def _run(sql: str, params: dict, cols: list[str]) -> dict:
    with db.tx() as c:
        rows = c.execute(sql, params).fetchall()
    return {"sql": " ".join(sql.split()), "params": {k: (v if not isinstance(v, date) else str(v)) for k, v in params.items()}, "columns": cols, "rows": rows}


COMPLETED = "t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND') AND NOT l.is_void"


def t_sales_by_department(a: SalesByDepartment, x: Ctx) -> dict:
    return _run(f"""SELECT l.dept_code, COALESCE(d.name,'Unknown department') AS department, SUM(l.qty) AS qty, SUM(l.amount) AS net_sales
        FROM transaction_lines l JOIN transactions t USING (store_id, seq) LEFT JOIN departments d ON d.code=l.dept_code
        WHERE {COMPLETED} AND t.store_id = ANY(%(stores)s) AND t.business_date BETWEEN %(date_from)s AND %(date_to)s
          AND (%(dept)s::text IS NULL OR l.dept_code = %(dept)s::text)
        GROUP BY 1,2 ORDER BY 4 DESC""", {"stores": x.stores(a.store), "date_from": a.date_from, "date_to": a.date_to, "dept": x.dept_code(a.dept)},
        ["dept_code", "department", "qty", "net_sales"])


def t_compare_periods(a: ComparePeriods, x: Ctx) -> dict:
    for f, t in ((a.a_from, a.a_to), (a.b_from, a.b_to)):
        if f > t:
            raise ValueError("a period starts after it ends")
    dept = x.dept_code(a.dept)
    if a.metric == "department_sales" and dept is None:
        raise ValueError("department_sales needs a department")
    value = {"department_sales": "SUM(l.amount) FILTER (WHERE l.dept_code=%(dept)s::text)", "total_sales": "SUM(l.amount)", "transactions": "COUNT(DISTINCT t.seq)"}[a.metric]
    return _run(f"""SELECT p.label AS period, p.f AS date_from, p.t AS date_to, COALESCE({value},0) AS value
        FROM (VALUES ('A', %(a_from)s::date, %(a_to)s::date), ('B', %(b_from)s::date, %(b_to)s::date)) AS p(label, f, t)
        LEFT JOIN (transactions t JOIN transaction_lines l USING (store_id, seq)) ON {COMPLETED} AND t.store_id = ANY(%(stores)s)
             AND t.business_date BETWEEN p.f AND p.t
        GROUP BY 1,2,3 ORDER BY 1""", {"stores": x.stores(a.store), "dept": dept, "a_from": a.a_from, "a_to": a.a_to, "b_from": a.b_from, "b_to": a.b_to},
        ["period", "date_from", "date_to", "value"])


def t_events_by_staff(a: EventsByStaff, x: Ctx) -> dict:
    return _run("""SELECT e.store_id, e.staff_id, COALESCE(s.name,'Unknown staff') AS staff_name, COUNT(*) AS events, SUM(e.amount) AS amount
        FROM events e LEFT JOIN staff s ON s.store_id=e.store_id AND s.staff_id=e.staff_id
        WHERE e.event_type = %(event)s AND e.store_id = ANY(%(stores)s) AND e.business_date BETWEEN %(date_from)s AND %(date_to)s
        GROUP BY 1,2,3 ORDER BY 4 DESC, 2 LIMIT %(limit)s""", {"event": a.event, "stores": x.stores(a.store), "date_from": a.date_from, "date_to": a.date_to, "limit": a.limit},
        ["store_id", "staff_id", "staff_name", "events", "amount"])


def t_daily_sales(a: DailySales, x: Ctx) -> dict:
    return _run(f"""SELECT t.business_date, SUM(l.amount) AS net_sales, COUNT(DISTINCT t.seq) AS transactions
        FROM transaction_lines l JOIN transactions t USING (store_id, seq)
        WHERE {COMPLETED} AND t.store_id = ANY(%(stores)s) AND t.business_date BETWEEN %(date_from)s AND %(date_to)s
        GROUP BY 1 ORDER BY 1""", {"stores": x.stores(a.store), "date_from": a.date_from, "date_to": a.date_to}, ["business_date", "net_sales", "transactions"])


def t_top_items(a: TopItems, x: Ctx) -> dict:
    order = "5" if a.by == "sales" else "4"
    return _run(f"""SELECT l.item_code, MAX(l.description) AS description, MAX(l.dept_code) AS dept_code, SUM(l.qty) AS qty, SUM(l.amount) AS net_sales
        FROM transaction_lines l JOIN transactions t USING (store_id, seq)
        WHERE {COMPLETED} AND l.item_code IS NOT NULL AND t.store_id = ANY(%(stores)s) AND t.business_date BETWEEN %(date_from)s AND %(date_to)s
          AND (%(dept)s::text IS NULL OR l.dept_code = %(dept)s::text)
        GROUP BY 1 ORDER BY {order} DESC, 1 LIMIT %(limit)s""", {"stores": x.stores(a.store), "date_from": a.date_from, "date_to": a.date_to, "dept": x.dept_code(a.dept), "limit": a.limit},
        ["item_code", "description", "dept_code", "qty", "net_sales"])


def t_tender_totals(a: TenderTotals, x: Ctx) -> dict:
    return _run("""SELECT tn.tender_type, COUNT(*) AS payments, SUM(tn.amount) AS amount
        FROM tenders tn JOIN transactions t USING (store_id, seq)
        WHERE t.status='COMPLETED' AND t.txn_type IN ('SALE','REFUND') AND t.store_id = ANY(%(stores)s) AND t.business_date BETWEEN %(date_from)s AND %(date_to)s
        GROUP BY 1 ORDER BY 3 DESC""", {"stores": x.stores(a.store), "date_from": a.date_from, "date_to": a.date_to}, ["tender_type", "payments", "amount"])


TOOLS = {"sales_by_department": (SalesByDepartment, t_sales_by_department, "Net sales and quantity per department over a date range."),
         "compare_periods": (ComparePeriods, t_compare_periods, "Compare one metric (a department's sales, total sales, or transaction count) between two date ranges."),
         "events_by_staff": (EventsByStaff, t_events_by_staff, "Count of voided lines, refunds, no-sales, cancelled sales or cash drops per staff member."),
         "daily_sales": (DailySales, t_daily_sales, "Net sales and transaction count per business day."),
         "top_items": (TopItems, t_top_items, "Best-selling items by quantity or sales."),
         "tender_totals": (TenderTotals, t_tender_totals, "Totals by payment type (cash, card, mobile, gift card, account).")}


# --------------------------------------------------------------------------------------------- answers
def _m(v) -> str:
    return f"${Decimal(v):,.2f}"


def _scope(a, x: Ctx) -> str:
    s = getattr(a, "store", None)
    return f" at {s}" if s else (" across all your stores" if len(x.visible) > 1 else f" at {x.visible[0]}")


def write_answer(tool: str, a, res: dict, x: Ctx) -> str:
    rows = res["rows"]
    if tool == "compare_periods":
        A, B = rows[0]["value"], rows[1]["value"]
        label = {"department_sales": f"{x.depts.get(x.dept_code(a.dept), '')} sales", "total_sales": "total sales", "transactions": "transactions"}[a.metric]
        fmt = (lambda v: str(int(v))) if a.metric == "transactions" else _m
        diff = Decimal(A) - Decimal(B)
        pct = f" ({diff / Decimal(B) * 100:+.1f}%)" if Decimal(B) != 0 else ""
        return (f"{label.capitalize()}{_scope(a, x)}: {fmt(A)} for {a.a_from} to {a.a_to} versus {fmt(B)} for {a.b_from} to {a.b_to}, "
                f"a change of {('+' if diff >= 0 else '-')}{fmt(abs(diff))}{pct}.")
    if not rows:
        return "No matching records in that period."
    if tool == "events_by_staff":
        top = rows[0]
        total = sum(r["events"] for r in rows)
        tie = [r for r in rows if r["events"] == top["events"]]
        who = " and ".join(f"{r['staff_name']} (staff {r['staff_id']}, {r['store_id']})" for r in tie)
        return (f"Most {EVENTS[a.event]}{_scope(a, x)} between {a.date_from} and {a.date_to}: {who} with {top['events']}"
                f"{' each' if len(tie) > 1 else ''}. The {len(rows)} staff listed account for {total} in total.")
    if tool == "sales_by_department":
        tot = sum((Decimal(r["net_sales"]) for r in rows), Z)
        if len(rows) == 1:
            return f"{rows[0]['department']}{_scope(a, x)} from {a.date_from} to {a.date_to}: {_m(rows[0]['net_sales'])} net sales, {Decimal(rows[0]['qty']):,.0f} units."
        return f"Net sales{_scope(a, x)} from {a.date_from} to {a.date_to}: {_m(tot)} across {len(rows)} departments; the largest is {rows[0]['department']} at {_m(rows[0]['net_sales'])}."
    if tool == "daily_sales":
        best = max(rows, key=lambda r: r["net_sales"])
        return f"{len(rows)} business days{_scope(a, x)}; the best day was {best['business_date']} with {_m(best['net_sales'])}. Total {_m(sum((Decimal(r['net_sales']) for r in rows), Z))}."
    if tool == "top_items":
        r = rows[0]
        return f"Top item by {'sales' if a.by == 'sales' else 'quantity'}{_scope(a, x)}: {r['description']} ({_m(r['net_sales'])}, {Decimal(r['qty']):,.0f} sold)."
    if tool == "tender_totals":
        tot = sum((Decimal(r["amount"]) for r in rows), Z)
        return f"Payments{_scope(a, x)} total {_m(tot)}; {rows[0]['tender_type']} is the largest at {_m(rows[0]['amount'])}."
    return ""


# --------------------------------------------------------------------------------------------- planners
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}


def _month_range(m: int, y: int) -> tuple[date, date]:
    first = date(y, m, 1)
    return first, (date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1))


class RulePlanner:
    """Deterministic fallback. Understands the common phrasings; anything else is declined, never guessed."""
    name = "rules"

    def plan(self, q: str, x: Ctx) -> tuple[str, dict]:
        s = q.lower()
        hi = x.hi
        if hi is None:
            raise Unanswerable("there is no data loaded yet")
        store = "BL01" if re.search(r"riverside|bl01", s) else "BL02" if re.search(r"old ?town|bl02", s) else None
        periods = self._periods(s, hi)
        dept = self._dept(s, x)
        base = {"store": store}
        if re.search(r"\b(void|voids|voided)\b|no[- ]?sale|refund|cancel+ed|cancel+ations?|cash drop", s):
            ev = ("VOID_LINE" if re.search(r"void", s) else "NO_SALE" if re.search(r"no[- ]?sale", s) else "REFUND" if "refund" in s
                  else "CASH_DROP_CANCELLED" if re.search(r"cancel+ed.*(cash )?drop|cash drop.*cancel", s) else "CASH_DROP" if "cash drop" in s else "CANCELLED")
            f, t = periods[0] if periods else (x.lo, hi)
            return "events_by_staff", {**base, "event": ev, "date_from": f, "date_to": t}
        if re.search(r"compar|versus|\bvs\b|than last|from last", s) and len(periods) >= 2:
            metric = "department_sales" if dept else "transactions" if re.search(r"transaction|customers|baskets", s) else "total_sales"
            return "compare_periods", {**base, "metric": metric, "dept": dept, "a_from": periods[0][0], "a_to": periods[0][1], "b_from": periods[1][0], "b_to": periods[1][1]}
        f, t = periods[0] if periods else (x.lo, hi)
        if re.search(r"top|best[- ]?sell|most popular|sells? the most|selling", s):
            return "top_items", {**base, "date_from": f, "date_to": t, "dept": dept, "by": "qty" if re.search(r"unit|quantity|most (items )?sold|how many", s) else "sales"}
        if re.search(r"tender|payment|pay |paid|card|cash|mobile|wallet", s) and not dept:
            return "tender_totals", {**base, "date_from": f, "date_to": t}
        if re.search(r"daily|per day|by day|each day|best day|worst day|trend", s):
            return "daily_sales", {**base, "date_from": f, "date_to": t}
        if re.search(r"sales|revenue|sold|selling|takings", s):
            return "sales_by_department", {**base, "date_from": f, "date_to": t, "dept": dept}
        raise Unanswerable("that is not something the available queries can answer")

    @staticmethod
    def _dept(s: str, x: Ctx) -> str | None:
        words = set(re.findall(r"[a-z]+", s)) | {w.rstrip("s") for w in re.findall(r"[a-z]+", s)}
        for code, name in x.depts.items():
            toks = [w.rstrip("s") for w in re.findall(r"[a-z]+", name.lower()) if len(w) >= 4 and w != "open"]
            if code != "99" and any(t in words for t in toks):
                return code
        return None

    @staticmethod
    def _periods(s: str, hi: date) -> list[tuple[date, date]]:
        out: list[tuple[int, tuple[date, date]]] = []
        def add(pos, rng): out.append((pos, rng))
        for m in re.finditer(r"(\d{4}-\d{2}-\d{2})\s*(?:to|and|-|through)\s*(\d{4}-\d{2}-\d{2})", s):
            add(m.start(), (date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))))
        if not out:
            for m in re.finditer(r"\d{4}-\d{2}-\d{2}", s):
                d = date.fromisoformat(m.group(0)); add(m.start(), (d, d))
        for m in re.finditer(r"this week|last week|previous week|past week|yesterday|today|last (\d+) days", s):
            k = m.group(0)
            if k == "this week" or k == "past week": r = (hi - timedelta(days=6), hi)
            elif k in ("last week", "previous week"): r = (hi - timedelta(days=13), hi - timedelta(days=7))
            elif k == "yesterday": r = (hi - timedelta(days=1),) * 2
            elif k == "today": r = (hi, hi)
            else: r = (hi - timedelta(days=int(m.group(1)) - 1), hi)
            add(m.start(), r)
        for m in re.finditer("|".join(MONTHS), s):
            add(m.start(), _month_range(MONTHS[m.group(0)], hi.year))
        return [r for _, r in sorted(out)]


PLAN_PROMPT = """You choose ONE query tool for a question about two retail stores, and fill in its parameters. You never write SQL and never compute numbers.
Today (the last business date in the data) is {today}; data starts {lo}. Stores: BL01 Riverside, BL02 Old Town (omit store for both).
'this week' = the 7 days ending today; 'last week' = the 7 days before that.
Departments (code name): {depts}
Tools: {tools}
Reply with JSON only: {{"tool": "<name>", "args": {{...}}}} or {{"tool": "none", "reason": "<why the tools cannot answer>"}}.
Dates are YYYY-MM-DD. For events_by_staff, event is one of {events}.
Question: {q}"""


class LLMPlanner:
    def __init__(self, provider: str, key: str, model: str, transport=None):
        from .ai.providers import _http_json
        # a question should not hang the page: short timeout, one retry; on failure the rules planner answers instead
        self.provider, self.key, self.model, self.name = provider, key, model, f"model:{provider}"
        self.transport = transport or (lambda url, headers, body: _http_json(url, headers, body, timeout=25, attempts=2))

    def plan(self, q: str, x: Ctx) -> tuple[str, dict]:
        tools = "; ".join(f"{n}({', '.join(c.model_fields)}): {d}" for n, (c, _, d) in TOOLS.items())
        text = PLAN_PROMPT.format(today=x.hi, lo=x.lo, depts=", ".join(f"{c} {n}" for c, n in x.depts.items()), tools=tools, events=", ".join(EVENTS), q=json.dumps(q))
        if self.provider == "anthropic":
            out = self.transport("https://api.anthropic.com/v1/messages", {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                                 {"model": self.model, "max_tokens": 400, "temperature": 0, "messages": [{"role": "user", "content": text}]})
            raw = "".join(p.get("text", "") for p in out.get("content", []))
        else:
            out = self.transport(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent", {"x-goog-api-key": self.key},
                                 {"contents": [{"parts": [{"text": text}]}], "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}})
            raw = out["candidates"][0]["content"]["parts"][0]["text"]
        try:
            j = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))
        except Exception:  # noqa: BLE001
            raise ValueError("the model's reply was not valid JSON")
        if j.get("tool") == "none":
            raise Unanswerable(str(j.get("reason") or "the available queries cannot answer that"))
        if j.get("tool") not in TOOLS or not isinstance(j.get("args"), dict):
            raise ValueError("the model chose an unknown tool")
        return j["tool"], j["args"]


def get_planner():
    name = (config.AI_PROVIDER or "local").lower()
    if name == "anthropic" and os.environ.get("ANTHROPIC_API_KEY"):
        return LLMPlanner("anthropic", os.environ["ANTHROPIC_API_KEY"], os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    if name == "gemini" and os.environ.get("GEMINI_API_KEY"):
        return LLMPlanner("gemini", os.environ["GEMINI_API_KEY"], os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"))
    return None


SUPPORTED = ["Sales by department, or one department's sales, for a week, month or date range",
             "Compare two periods (for example bakery sales this week and last week)",
             "Which staff member had the most voids, refunds, no-sales, cancelled sales or cash drops",
             "Best-selling items", "Sales per day", "Totals by payment type"]


def ask(question: str, allowed_stores: list[str] | None = None, planner=None) -> dict:
    q = (question or "").strip()
    if not q or len(q) > 500:
        return {"question": q, "answered": False, "answer": "Please ask a question (up to 500 characters).", "supported": SUPPORTED}
    x = Ctx(allowed_stores)
    plans = [p for p in ((planner if planner is not None else get_planner()), RulePlanner()) if p]
    last_err, fallback_note = "", None
    for p in plans:
        try:
            tool, args = p.plan(q, x)
            cls, fn, _ = TOOLS[tool]
            a = cls.model_validate(args)                    # types, enums, date order, row limits
            res = fn(a, x)                                  # store / department checks, then the fixed SQL
            return {"question": q, "answered": True, "planner": p.name, "fallback_note": fallback_note, "tool": tool, "params": json.loads(a.model_dump_json()),
                    "answer": write_answer(tool, a, res, x), "query": {"sql": res["sql"], "params": res["params"]},
                    "columns": res["columns"], "rows": json.loads(json.dumps(res["rows"], default=str))}
        except Unanswerable as e:
            last_err = str(e)
            break                                           # a clear "cannot answer" is final, whichever planner said it
        except PermissionError as e:
            return {"question": q, "answered": False, "answer": str(e), "supported": SUPPORTED}
        except Exception as e:  # noqa: BLE001 - any bad plan (invalid JSON, schema, unknown store) falls back to the rules planner
            last_err = str(e).splitlines()[0] if str(e) else type(e).__name__
            fallback_note = f"{p.name} could not be used ({last_err}); rules planner used"
    return {"question": q, "answered": False, "answer": f"I can't answer that from the data: {last_err}.", "supported": SUPPORTED}
