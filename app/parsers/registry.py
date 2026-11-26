"""Pick a parser from the file's own header, never from the extension.
A future v4 only needs a new entry here plus its parser module."""
from __future__ import annotations
import re

from ..money import ParseError
from . import hubfiles, summary, tlog_v2, tlog_v3

_NAME = re.compile(r"^(TLOG|SHIFT|EOD|PRICELIST|ACK|REJ)_")


def kind_from_name(name: str) -> str | None:
    m = _NAME.match(name)
    return m.group(1) if m else None


def sniff(data: bytes) -> tuple[str, str]:
    """Return (kind, format) by looking at the content head."""
    head = data[:600].decode("utf-8", "replace")
    if "<TransactionLog" in head:
        return "TLOG", "v2"
    if '"tlog/' in head:
        return "TLOG", "v3"
    if "<ShiftClose" in head:
        return "SHIFT", "v2"
    if "<EndOfDay" in head:
        return "EOD", "v2"
    if '"shift/' in head:
        return "SHIFT", "v3"
    if '"endofday/' in head:
        return "EOD", "v3"
    if "<PriceList" in head:
        return "PRICELIST", "v2"
    if "<ChangeAck" in head:
        return "ACK", "v2"
    if "<ChangeReject" in head:
        return "REJ", "v2"
    raise ParseError("unrecognised file content")


def parse(kind: str, fmt: str, data: bytes):
    if kind == "TLOG":
        return (tlog_v2 if fmt == "v2" else tlog_v3).parse(data)
    if kind in ("SHIFT", "EOD"):
        return (summary.parse_v2 if fmt == "v2" else summary.parse_v3)(data)
    if kind == "PRICELIST":
        return hubfiles.parse_pricelist(data)
    if kind in ("ACK", "REJ"):
        return hubfiles.parse_change_result(data)
    raise ParseError(f"no parser for {kind}")
