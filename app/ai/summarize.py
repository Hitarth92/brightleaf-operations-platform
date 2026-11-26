"""Stage 2 of the loss-prevention summary: a model ranks, groups and explains findings that code already detected.

Guard rails, all enforced in code:
  * the model only sees the findings (ids, facts); it never sees raw transaction data it could invent from
  * it may only cite existing finding ids; transaction links come from the findings, not from the model
  * every number in its text must already appear in the cited findings' facts
  * every HIGH finding must be covered
Any breach -> the code-written text for those findings is used instead and the reason is recorded."""
from __future__ import annotations
import json
import re
from dataclasses import asdict

from pydantic import BaseModel, ValidationError

from .providers import ProviderError, ProviderUnavailable, _http_json


class Statement(BaseModel):
    finding_ids: list[str]
    text: str


class SummaryOut(BaseModel):
    headline: str
    statements: list[Statement]          # most important first


SCHEMA = SummaryOut.model_json_schema()
PROMPT = """You write the end-of-day loss-prevention note for the owner of two neighbourhood markets.
You are given FINDINGS detected by rules. Rank them by importance, group related findings (for example several findings about the same person),
and explain each group in 1-2 plain sentences. Rules:
- Use only facts present in the findings. Do not add numbers, names or times that are not in them.
- Do not accuse anyone. Say what happened and that it needs review.
- Cite finding ids exactly as given in finding_ids. Cover every HIGH finding.
- Most important statement first."""


def numbers_in(x) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", x if isinstance(x, str) else json.dumps(x, default=str)))


def template(findings) -> dict:
    """Deterministic, code-written summary. Always available; also the fallback."""
    if not findings:
        return {"headline": "No unusual activity detected by the rules.", "statements": []}
    hi = sum(f.severity == "high" for f in findings)
    return {"headline": f"{len(findings)} item(s) need review, {hi} high priority.",
            "statements": [{"finding_ids": [f.id], "text": f"{f.title}. {f.detail}"} for f in findings]}


def check(out: SummaryOut, findings) -> tuple[bool, str]:
    ids = {f.id for f in findings}
    cited = set()
    allowed = set()
    for st in out.statements:
        for i in st.finding_ids:
            if i not in ids:
                return False, f"cited unknown finding id {i!r}"
            cited.add(i)
        for f in findings:
            if f.id in st.finding_ids:
                allowed |= numbers_in(f.facts) | numbers_in(f.title) | numbers_in(f.detail) | {str(t["seq"]) for t in f.transactions}
                for t in f.transactions:
                    allowed |= numbers_in(t["time"])
        extra = numbers_in(st.text) - allowed
        if extra:
            return False, f"text contains numbers not in the findings: {sorted(extra)}"
    missing = [f.id for f in findings if f.severity == "high" and f.id not in cited]
    if missing:
        return False, f"high-priority findings not covered: {missing}"
    return True, ""


class LLMSummarizer:
    def __init__(self, provider: str, key: str, model: str, transport=_http_json):
        self.provider, self.key, self.model, self.transport = provider, key, model, transport

    def call(self, payload: str, feedback: str | None) -> dict:
        text = PROMPT + (f"\n\nYour previous answer was rejected: {feedback}\nFix it." if feedback else "") + "\n\nFINDINGS:\n" + payload
        if self.provider == "anthropic":
            out = self.transport("https://api.anthropic.com/v1/messages", {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                                 {"model": self.model, "max_tokens": 2500, "temperature": 0,
                                  "tools": [{"name": "write_summary", "description": "Write the summary", "input_schema": SCHEMA}],
                                  "tool_choice": {"type": "tool", "name": "write_summary"}, "messages": [{"role": "user", "content": text}]})
            for p in out.get("content", []):
                if p.get("type") == "tool_use":
                    return p["input"]
            raise ProviderError("no tool call in reply")
        from .providers import _gemini_schema
        out = self.transport(f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent", {"x-goog-api-key": self.key},
                             {"contents": [{"parts": [{"text": text}]}], "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": _gemini_schema(SCHEMA)}})
        try:
            return json.loads(out["candidates"][0]["content"]["parts"][0]["text"])
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise ProviderError(f"unreadable reply: {e}")


def get_summarizer(name: str | None = None):
    import os
    from .. import config
    name = (name or config.AI_PROVIDER or "local").lower()
    if name == "anthropic" and os.environ.get("ANTHROPIC_API_KEY"):
        return LLMSummarizer("anthropic", os.environ["ANTHROPIC_API_KEY"], os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    if name == "gemini" and os.environ.get("GEMINI_API_KEY"):
        return LLMSummarizer("gemini", os.environ["GEMINI_API_KEY"], os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"))
    return None


def summarize(findings, summarizer=None) -> tuple[dict, str, str | None]:
    """Returns (summary, generated_by, fallback_reason). summary statements carry code-derived transaction links."""
    by_id = {f.id: f for f in findings}
    out, by, why = None, "rules", None
    if summarizer and findings:
        payload = json.dumps([{"id": f.id, "severity": f.severity, "title": f.title, "detail": f.detail, "facts": f.facts, "staff": f.staff_name} for f in findings], default=str)
        feedback = None
        for _ in range(2):
            try:
                cand = SummaryOut.model_validate(summarizer.call(payload, feedback))
                ok, reason = check(cand, findings)
                if ok:
                    out, by = cand.model_dump(), f"model:{summarizer.provider}"
                    break
                feedback = reason
                why = reason
            except ValidationError as e:
                feedback = why = f"schema: {e.errors()[0]['msg']}"
            except (ProviderError, ProviderUnavailable) as e:
                why = str(e)
                break
    if out is None:
        out = template(findings)
        if summarizer is None:
            why = None if not findings else "no model configured: summary written by rules"
    stmts = []
    for i, st in enumerate(out["statements"], 1):
        seen, links = set(), []
        for fid in st["finding_ids"]:
            for t in by_id[fid].transactions:
                if t["seq"] not in seen:
                    seen.add(t["seq"]); links.append({"store": by_id[fid].store_id, "seq": t["seq"], "time": t["time"], "kind": t["kind"]})
        sev = max((by_id[f].severity for f in st["finding_ids"]), key=lambda s: {"high": 3, "medium": 2, "low": 1}[s])
        stmts.append({"rank": i, "text": st["text"], "severity": sev, "finding_ids": st["finding_ids"], "rules": sorted({by_id[f].rule for f in st["finding_ids"]}), "transactions": links})
    return {"headline": out["headline"], "statements": stmts}, by, why
