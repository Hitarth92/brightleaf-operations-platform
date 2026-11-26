"""Folder watcher. Polls the hub outbox, imports unseen files. It never touches the files.

Polling (not OS file events) is deliberate: it also works on network shares, and a restart simply
re-lists the folder and imports whatever is missing, so catching up after downtime needs no special code."""
from __future__ import annotations
import logging
import threading
import time
from pathlib import Path

from . import config
from .importer import Importer, Result
from .parsers import registry
from .money import ParseError

log = logging.getLogger("watcher")
SKIP_SUFFIX = (".tmp", ".part", ".swp")


def content_time(path: Path):
    """When the hub wrote the file, taken from its content (file mtimes are not reliable)."""
    try:
        data = path.read_bytes()
        kind, fmt = registry.sniff(data)
        o = registry.parse(kind, fmt, data)
        for attr in ("created", "closed", "processed", "exported"):
            if getattr(o, attr, None):
                return getattr(o, attr)
    except Exception:  # noqa: BLE001 - ordering only; real errors are reported by the importer
        pass
    from datetime import datetime
    return datetime.fromtimestamp(path.stat().st_mtime)


def stable(path: Path, wait: float = 0.2) -> bool:
    """A file still being written changes size; wait for it to settle."""
    try:
        s1 = path.stat().st_size
        time.sleep(wait)
        return s1 == path.stat().st_size
    except OSError:
        return False


class Watcher:
    def __init__(self, outbox: Path | None = None, interval: float | None = None):
        self.outbox = Path(outbox or config.HUB_OUTBOX)
        self.interval = interval or config.POLL_SECONDS
        self.importer = Importer()
        self.seen: dict[str, tuple[int, float]] = {}      # name -> (size, mtime) already handled this run
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.last_results: list[Result] = []
        self.paused = False

    def scan_once(self) -> list[Result]:
        if not self.outbox.exists():
            return []
        files = [p for p in self.outbox.iterdir() if p.is_file() and not p.name.endswith(SKIP_SUFFIX)]
        todo = []
        for p in files:
            st = p.stat()
            if self.seen.get(p.name) != (st.st_size, st.st_mtime):
                todo.append(p)
        todo.sort(key=lambda p: (content_time(p), p.name))
        out = []
        for p in todo:
            if not stable(p):
                continue
            st = p.stat()
            try:
                r = self.importer.import_path(p)
            except Exception as e:  # noqa: BLE001 - one bad file must never stop the loop
                log.exception("import failed for %s", p.name)
                r = Result(p.name, "ERROR", reason=str(e))
            if r.status != "ERROR":
                self.seen[p.name] = (st.st_size, st.st_mtime)
            if r.status != "ALREADY_SEEN":
                log.info("%s -> %s accepted=%s dup=%s flagged=%s %s", r.file, r.status, r.accepted, r.duplicates, r.flagged, r.reason or "")
                out.append(r)
        self.last_results = (self.last_results + out)[-200:]
        return out

    def _loop(self):
        while not self._stop.is_set():
            if not self.paused:
                try:
                    self.scan_once()
                except Exception:  # noqa: BLE001
                    log.exception("scan failed")
            self._stop.wait(self.interval)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True, name="outbox-watcher")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
