"""Extraction providers. Each returns raw JSON (a dict) for an invoice file; the pipeline validates it.

  local      pdftotext + layout rules. No network, no key. Text PDFs only (cannot read photos or scans).
  anthropic  Claude with vision and a forced tool call (structured output). Needs ANTHROPIC_API_KEY.
  gemini     Gemini with vision and a response schema. Needs GEMINI_API_KEY.
  fixture    Test double that returns the transcribed ground truth. For automated tests only, never for the eval.

Selected with AI_PROVIDER. Keys come from the environment only."""
from __future__ import annotations
import base64
import json
import os
import re
import subprocess
import time
import urllib.request
import urllib.error
from datetime import datetime

from .schema import JSON_SCHEMA, PROMPT


class ProviderUnavailable(Exception):
    """This provider cannot read this file (no key, or an image without a vision model)."""


class ProviderError(Exception):
    """The provider call failed (network, quota, malformed reply)."""


def _http_json(url: str, headers: dict, body: dict, timeout: int = 120, attempts: int = 3) -> dict:
    """POST JSON. Temporary provider errors (429, 500, 502, 503, 504, network) are retried with a short back-off."""
    data = json.dumps(body).encode()
    for n in range(1, attempts + 1):
        req = urllib.request.Request(url, data=data, headers={"content-type": "application/json", **headers}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and n < attempts:
                time.sleep(2 ** n)
                continue
            raise ProviderError(f"HTTP {e.code}: {e.read()[:300].decode('utf-8', 'replace')}")
        except (urllib.error.URLError, TimeoutError) as e:
            if n < attempts:
                time.sleep(2 ** n)
                continue
            raise ProviderError(f"network error: {e}")


class Provider:
    name = "base"

    def extract(self, data: bytes, mime: str, filename: str, feedback: str | None = None) -> dict:
        raise NotImplementedError


class AnthropicProvider(Provider):
    name = "anthropic"
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, key: str | None = None, model: str | None = None, transport=_http_json):
        self.key = key or os.environ.get("ANTHROPIC_API_KEY")
        self.model = model or os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")
        self.transport = transport
        if not self.key:
            raise ProviderUnavailable("ANTHROPIC_API_KEY is not set")

    def extract(self, data, mime, filename, feedback=None):
        b64 = base64.b64encode(data).decode()
        block = ({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}} if mime == "application/pdf"
                 else {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}})
        text = PROMPT + (f"\n\nYour previous answer was rejected: {feedback}\nFix it and answer again." if feedback else "")
        body = {"model": self.model, "max_tokens": 4000, "temperature": 0,
                "tools": [{"name": "record_invoice", "description": "Record the extracted invoice", "input_schema": JSON_SCHEMA}],
                "tool_choice": {"type": "tool", "name": "record_invoice"},
                "messages": [{"role": "user", "content": [block, {"type": "text", "text": text}]}]}
        out = self.transport(self.URL, {"x-api-key": self.key, "anthropic-version": "2023-06-01"}, body)
        for part in out.get("content", []):
            if part.get("type") == "tool_use" and part.get("name") == "record_invoice":
                return part["input"]
        raise ProviderError("model reply contained no record_invoice tool call")


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, key: str | None = None, model: str | None = None, transport=_http_json):
        self.key = key or os.environ.get("GEMINI_API_KEY")
        self.model = model or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
        self.transport = transport
        if not self.key:
            raise ProviderUnavailable("GEMINI_API_KEY is not set")

    def extract(self, data, mime, filename, feedback=None):
        text = PROMPT + (f"\n\nYour previous answer was rejected: {feedback}\nFix it and answer again." if feedback else "")
        body = {"contents": [{"parts": [{"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}}, {"text": text}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": _gemini_schema(JSON_SCHEMA)}}
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        out = self.transport(url, {"x-goog-api-key": self.key}, body)
        try:
            return json.loads(out["candidates"][0]["content"]["parts"][0]["text"])
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            raise ProviderError(f"unreadable Gemini reply: {e}")


def _gemini_schema(s: dict) -> dict:
    """Gemini accepts a subset of JSON Schema: inline $refs, drop titles/defaults, turn anyOf-null into nullable."""
    defs = s.get("$defs", {})

    def walk(n):
        if isinstance(n, dict):
            if "$ref" in n:
                return walk(defs[n["$ref"].split("/")[-1]])
            if "anyOf" in n:
                non_null = [x for x in n["anyOf"] if x.get("type") != "null"]
                out = walk(non_null[0]) if non_null else {"type": "string"}
                out["nullable"] = True
                return out
            return {k: walk(v) for k, v in n.items() if k not in ("title", "default", "$defs")}
        if isinstance(n, list):
            return [walk(x) for x in n]
        return n
    return walk({k: v for k, v in s.items() if k != "$defs"})


class LocalTextProvider(Provider):
    """Reads text PDFs with pdftotext and layout rules. Honest limits: photos and scans have no text layer,
    so it raises ProviderUnavailable and the invoice goes to manual entry."""
    name = "local"

    def extract(self, data, mime, filename, feedback=None):
        if mime != "application/pdf":
            raise ProviderUnavailable("photo: needs a vision model (set AI_PROVIDER=anthropic or gemini)")
        try:
            text = subprocess.run(["pdftotext", "-layout", "-", "-"], input=data, capture_output=True, timeout=30, check=True).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError) as e:
            raise ProviderError(f"pdftotext failed: {e}")
        if len(text.strip()) < 40:
            raise ProviderUnavailable("scanned PDF without a text layer: needs a vision model")
        return parse_invoice_text(text)


_MONEY = r"-?\d[\d,]*\.\d{2}"


def parse_invoice_text(text: str) -> dict:
    L = [l.rstrip() for l in text.splitlines()]
    supplier = next((l.strip().split("   ")[0].strip() for l in L if l.strip()), "")

    def hdr(label):
        m = re.search(label + r":?\s{2,}(\S.*?)\s*$", text, re.M)
        return m.group(1).strip() if m else None
    d = hdr("Invoice Date")
    date = datetime.strptime(d, "%m/%d/%Y").strftime("%Y-%m-%d") if d else ""
    bill = None
    for i, l in enumerate(L):
        if l.strip().startswith("BILL TO"):
            bill = L[i + 1].strip().split("   ")[0].strip()
            break
    lines, fees, discounts = [], [], []
    for l in L:
        m = re.match(rf"^\s*(\d{{12}})\s+(.+?)\s{{2,}}(\d+)\s+(\d+)\s+({_MONEY})\s+({_MONEY})\s*$", l)
        if m:
            lines.append({"item_code": m[1], "description": m[2].strip(), "cases": m[3], "units_per_case": m[4], "pack_raw": None, "case_cost": m[5], "line_total": m[6]})
            continue
        m = re.match(rf"^\s*(\S.+?)\s{{2,}}(\d+)\s+(EA|\d+/CS)\s+({_MONEY})\s+({_MONEY})\s*$", l)
        if m:
            upc = "1" if m[3] == "EA" else m[3].split("/")[0]
            lines.append({"item_code": None, "description": m[1].strip(), "cases": m[2], "units_per_case": upc, "pack_raw": m[3], "case_cost": m[4], "line_total": m[5]})
    in_tail = False
    sub = tot = None
    for l in L:
        if re.match(r"^\s*Subtotal\s", l):
            in_tail = True
            sub = re.search(_MONEY, l)[0]
            continue
        if re.match(r"^\s*TOTAL DUE", l):
            tot = re.search(_MONEY, l)[0]
            break
        if in_tail:
            m = re.match(rf"^\s*(\S.*?)\s{{2,}}({_MONEY})\s*$", l)
            if m:
                (discounts if m[2].startswith("-") else fees).append({"name": m[1].strip(), "amount": m[2]})
    if tot is None:
        raise ProviderError("could not find TOTAL DUE")
    return {"supplier": supplier, "invoice_no": hdr("Invoice No.") or "", "date": date, "terms": hdr("Terms"), "bill_to": bill,
            "lines": lines, "fees": fees, "discounts": discounts, "printed_subtotal": sub, "printed_total": tot}


class FixtureProvider(Provider):
    """Tests only: returns the transcribed ground truth, so the rest of the pipeline can be tested offline."""
    name = "fixture"

    def __init__(self, truth_path=None):
        from pathlib import Path
        p = Path(truth_path or Path(__file__).resolve().parents[2] / "eval" / "invoice_ground_truth.json")
        self.truth = {i["file"]: i for i in json.loads(p.read_text())["invoices"]}

    def extract(self, data, mime, filename, feedback=None):
        t = self.truth.get(filename)
        if not t:
            raise ProviderUnavailable("no fixture for this file")
        return {"supplier": t["supplier"], "invoice_no": t["invoice_no"], "date": t["date"], "terms": t.get("terms"),
                "bill_to": "Brightleaf Market - " + {"BL01": "Riverside", "BL02": "Old Town"}[t["store"]],
                "lines": [{"item_code": l["item_code"], "description": l["description"], "cases": str(l["cases"]), "units_per_case": str(l["units_per_case"]),
                           "pack_raw": l.get("pack_raw"), "case_cost": l["case_cost"], "line_total": l["line_total"],
                           "handwritten_note": (t.get("handwritten") or {}).get("note") if i == (t.get("handwritten") or {}).get("line_index") else None}
                          for i, l in enumerate(t["lines"])],
                "fees": [f for f in t["fees"]], "discounts": [f for f in t["discounts"]],
                "printed_subtotal": t["subtotal"], "printed_total": t["total"]}


def get_provider(name: str | None = None) -> Provider:
    from .. import config
    name = (name or config.AI_PROVIDER or "local").lower()
    if name == "anthropic":
        return AnthropicProvider()
    if name == "gemini":
        return GeminiProvider()
    if name == "fixture":
        return FixtureProvider()
    return LocalTextProvider()
