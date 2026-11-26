#!/usr/bin/env python3
"""Brightleaf in-store hub simulator (standalone, standard library only).

Plays the hub for both stores:
  * replays the provided outbox files into a live outbox over time (content time order, adjustable speed)
  * watches the inbox, validates change files against the exchange spec, applies them to its own price
    list and writes ACK_ / REJ_ files back to the outbox
  * on request re-emits an already sent file (as a copy, like the hub's "-1" file) or emits a damaged file
  * keeps its state on disk, so it can be stopped and restarted, and keeps running when the platform is down

It shares no code with the platform: the only interface is the two folders.

Usage:
  python simulator/hub_sim.py run --source ../data_package/outbox --outbox runtime/hub/outbox --inbox runtime/hub/inbox --day-seconds 60
  python simulator/hub_sim.py reemit TLOG_BL01_000010.xml        # talks to the running simulator
  python simulator/hub_sim.py damage TLOG_BL01_000010.xml
  python simulator/hub_sim.py pricelist BL01
  python simulator/hub_sim.py status
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import quoteattr

CONTROL_PORT = int(os.environ.get("HUB_SIM_PORT", "8765"))   # override with HUB_SIM_PORT to run several simulators
STORES = {"BL01", "BL02"}
MSG = {
    "E301": "Store id does not match this hub.",
    "E302": "File is not well-formed XML or is missing required elements.",
    "E312": "Variant is required. Send 000 for the base item.",
    "E315": "Description longer than 24 characters.",
    "E318": "Price must be greater than 0.00 and at most 999.99 with exactly 2 decimal places.",
    "E320": "Department does not exist.",
    "E321": "Tax group does not exist.",
    "E330": "Item not found for update or deactivate.",
    "E331": "Item already exists; cannot add.",
    "E410": "Account maintenance is not accepted. Create and edit business accounts at the hub terminal.",
}
FILE_TS = "%Y-%m-%d %H:%M:%S"


def content_time(data: bytes) -> datetime | None:
    """When the hub wrote the file, read from its own content (file mtimes carry no information)."""
    head = data[:700].decode("utf-8", "replace")
    for pat in (r'created="([^"]+)"', r'closed="([^"]+)"', r'processed="([^"]+)"', r'exported="([^"]+)"',
                r'"createdAt":\s*"([^"]+)"', r'"closedAt":\s*"([^"]+)"'):
        m = re.search(pat, head)
        if m:
            try:
                v = m.group(1)
                return datetime.strptime(v, FILE_TS) if "T" not in v else datetime.fromisoformat(v).replace(tzinfo=None)
            except ValueError:
                pass
    return None


class Hub:
    def __init__(self, source: Path, outbox: Path, inbox: Path, state_path: Path, log_path: Path, day_seconds: float, pricelist_first: bool):
        self.source, self.outbox, self.inbox = source, outbox, inbox
        self.state_path, self.log_path = state_path, log_path
        self.day_seconds = day_seconds
        self.pricelist_first = pricelist_first
        self.lock = threading.RLock()
        self.paused = False
        self.stop = threading.Event()
        self.outbox.mkdir(parents=True, exist_ok=True)
        (self.inbox / "processed").mkdir(parents=True, exist_ok=True)
        self.state = self._load_state()
        self.sim_now: datetime | None = None
        self.queue = self._build_queue()
        self.log("simulator ready: %d source files, %d already emitted" % (len(self.queue), len(self.state["emitted"])))

    # ------------------------------------------------------------------ state
    def _load_state(self) -> dict:
        if self.state_path.exists():
            return json.loads(self.state_path.read_text())
        st = {"emitted": [], "applied": {}, "prices": {}, "copies": 0, "sim_progress": None}
        # Baseline price lists: the hub's price list as exported at the end of the period.
        for store in STORES:
            f = self.source / f"PRICELIST_{store}.xml"
            if f.exists():
                st["prices"][store] = parse_pricelist(f.read_bytes())
        # Changes the hub already applied before this period's data (their ACKs are replayed from the source).
        # An ACK whose file result is APPLIED or PARTIAL means the change id was consumed. A REJ (whole file) was not.
        for f in sorted(self.source.glob("ACK_*.xml")):
            m = re.match(r"ACK_(BL\d+)_(CHG-[\d-]+)\.xml", f.name)
            root = ET.fromstring(f.read_bytes())
            if m and root.get("result") in ("APPLIED", "PARTIAL"):
                st["applied"].setdefault(m.group(1), []).append(m.group(2))
        return st

    def save(self):
        with self.lock:
            tmp = self.state_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.state))
            tmp.replace(self.state_path)

    def log(self, msg: str):
        line = f"{datetime.now().strftime('%H:%M:%S')} {msg}"
        print(line, flush=True)
        with open(self.log_path, "a") as f:
            f.write(line + "\n")

    # ----------------------------------------------------------------- replay
    def _build_queue(self):
        items = []
        for p in self.source.iterdir():
            if not p.is_file():
                continue
            t = content_time(p.read_bytes()) or datetime.fromtimestamp(0)
            items.append((t, p.name, p))
        items.sort(key=lambda x: (x[0], x[1]))
        return items

    def write_out(self, name: str, data: bytes, stamp: datetime | None = None):
        """Atomic write: <name>.tmp then rename, so a reader never sees a half-written file."""
        tmp = self.outbox / (name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(self.outbox / name)
        ts = (stamp or datetime.now()).timestamp()
        os.utime(self.outbox / name, (ts, ts))

    def emit(self, p: Path, t: datetime):
        with self.lock:
            if p.name in self.state["emitted"]:
                return
            self.write_out(p.name, p.read_bytes())
            self.state["emitted"].append(p.name)
            self.save()
        self.log(f"EMIT {p.name} (hub time {t})")

    def replay(self):
        if not self.queue:
            return
        t0 = self.queue[0][0]
        if self.pricelist_first:
            for t, name, p in self.queue:
                if name.startswith("PRICELIST_"):
                    self.emit(p, t)
        wall0 = time.time()
        factor = 86400.0 / self.day_seconds if self.day_seconds > 0 else None
        for t, name, p in self.queue:
            if self.stop.is_set():
                return
            while self.paused and not self.stop.is_set():
                time.sleep(0.2)
            if name in self.state["emitted"]:
                continue
            if factor:
                due = (t - t0).total_seconds() / factor
                while time.time() - wall0 < due and not self.stop.is_set():
                    time.sleep(min(0.2, max(0.0, due - (time.time() - wall0))))
            self.sim_now = t
            self.emit(p, t)
        self.log("replay finished: every source file emitted")

    # ------------------------------------------------------------ change files
    def inbox_loop(self):
        while not self.stop.is_set():
            try:
                for p in sorted(self.inbox.iterdir()):
                    if p.is_file() and not p.name.endswith(".tmp"):
                        self.process_change(p)
            except Exception as e:  # noqa: BLE001
                self.log(f"inbox error: {e}")
            time.sleep(1.0)       # the real hub polls every 30 s; shortened so demos are quick

    def now(self) -> datetime:
        return (self.sim_now or datetime.now()).replace(microsecond=0)

    def process_change(self, p: Path):
        data = p.read_bytes()
        self.log(f"CHANGE FILE {p.name} received")
        change_id = None
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            m = re.search(rb'changeId="([^"]+)"', data)
            return self.finish(p, self.reject(m.group(1).decode() if m else p.stem, None, "E302"))
        change_id = root.attrib.get("changeId") or p.stem
        store = root.attrib.get("storeId", "")
        if root.tag != "ChangeFile" or root.find("Items") is None:
            return self.finish(p, self.reject(change_id, store or None, "E302"))
        if store not in STORES:
            return self.finish(p, self.reject(change_id, store, "E301"))
        if any(el.tag not in ("ChangeFile", "Items", "Item") for el in root.iter()):
            return self.finish(p, self.reject(change_id, store, "E410"))
        with self.lock:
            if change_id in self.state["applied"].get(store, []):
                n = 1
                while (self.outbox / f"ACK_{store}_{change_id}-dup{n}.xml").exists():
                    n += 1
                xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<ChangeAck changeId={quoteattr(change_id)} storeId={quoteattr(store)} '
                       f'processed="{self.now().strftime(FILE_TS)}" result="ALREADY_APPLIED"/>\n')
                self.write_out(f"ACK_{store}_{change_id}-dup{n}.xml", xml.encode(), self.now())
                self.log(f"ACK {store} {change_id} ALREADY_APPLIED")
                return self.finish(p, None)
            results, applied = [], 0
            prices = self.state["prices"][store]
            for it in root.find("Items").findall("Item"):
                r = self.apply_item(prices, it)
                results.append(r)
                applied += r["result"] == "APPLIED"
            result = "APPLIED" if applied == len(results) else ("REJECTED" if applied == 0 else "PARTIAL")
            lines = []
            for r in results:
                a = f'code={quoteattr(r["code"])} variant={quoteattr(r["variant"])} action={quoteattr(r["action"])} result="{r["result"]}"'
                if r["result"] == "REJECTED":
                    a += f' errorCode="{r["err"]}" message={quoteattr(MSG[r["err"]])}'
                lines.append(f"  <ItemResult {a}/>")
            xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<ChangeAck changeId={quoteattr(change_id)} storeId={quoteattr(store)} '
                   f'processed="{self.now().strftime(FILE_TS)}" result="{result}">\n' + "\n".join(lines) + "\n</ChangeAck>\n")
            self.write_out(f"ACK_{store}_{change_id}.xml", xml.encode(), self.now())
            self.state["applied"].setdefault(store, []).append(change_id)
            self.save()
            self.log(f"ACK {store} {change_id} {result} ({applied}/{len(results)} items)")
        self.finish(p, None)

    def reject(self, change_id, store, code):
        store = store if store in STORES else "BL00"
        xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<ChangeReject changeId={quoteattr(change_id)} storeId={quoteattr(store)} '
               f'processed="{self.now().strftime(FILE_TS)}" errorCode="{code}" message={quoteattr(MSG[code])}/>\n')
        self.write_out(f"REJ_{store}_{change_id}.xml", xml.encode(), self.now())
        self.log(f"REJ {store} {change_id} {code}")

    def finish(self, p: Path, _):
        dest = self.inbox / "processed" / p.name
        if dest.exists():
            dest = self.inbox / "processed" / f"{p.stem}-{int(time.time())}{p.suffix}"
        p.replace(dest)

    def apply_item(self, pl: dict, it: ET.Element) -> dict:
        a = it.attrib
        action, code, variant = a.get("action", ""), a.get("code", ""), a.get("variant")
        res = {"code": code, "variant": variant or "", "action": action, "result": "REJECTED", "err": None}

        def bad(e):
            res["err"] = e
            return res
        if not variant:
            return bad("E312")
        key = f"{code}|{variant}"
        exists = key in pl["items"]
        if "description" in a and len(a["description"]) > 24:
            return bad("E315")
        if "price" in a:
            s = a["price"]
            try:
                ok = re.fullmatch(r"\d+\.\d{2}", s) and Decimal("0.00") < Decimal(s) <= Decimal("999.99")
            except InvalidOperation:
                ok = False
            if not ok:
                return bad("E318")
        if "dept" in a and a["dept"] not in pl["departments"]:
            return bad("E320")
        if "taxGroup" in a and a["taxGroup"] not in pl["taxGroups"]:
            return bad("E321")
        if action == "add":
            for need, err in (("description", "E315"), ("price", "E318"), ("dept", "E320"), ("taxGroup", "E321")):
                if need not in a:
                    return bad(err)
            if exists:
                return bad("E331")
            pl["items"][key] = {"code": code, "variant": variant, "description": a["description"], "dept": a["dept"], "price": a["price"],
                                "taxGroup": a["taxGroup"], "minAge": a.get("minAge", "0"), "unit": a.get("unit", "EA"),
                                "containers": a.get("containers", "0"), "active": "Y"}
        elif action in ("update", "deactivate"):
            if not exists:
                return bad("E330")
            if action == "deactivate":
                pl["items"][key]["active"] = "N"
            else:
                for k in ("price", "description", "dept", "taxGroup", "minAge", "unit", "containers"):
                    if k in a:
                        pl["items"][key][k] = a[k]
        else:
            return bad("E302")
        res["result"], res["err"] = "APPLIED", None
        return res

    # --------------------------------------------------------------- commands
    def reemit(self, name: str) -> str:
        with self.lock:
            src = self.outbox / name
            if not src.exists():
                return f"not found in outbox: {name}"
            self.state["copies"] += 1
            stem, ext = os.path.splitext(name)
            n = 1
            while (self.outbox / f"{stem}-{n}{ext}").exists():
                n += 1
            new = f"{stem}-{n}{ext}"
            self.write_out(new, src.read_bytes())
            self.save()
        self.log(f"RE-EMIT {name} as {new}")
        return f"re-emitted as {new}"

    def damage(self, name: str) -> str:
        src = self.outbox / name
        if not src.exists():
            return f"not found in outbox: {name}"
        data = src.read_bytes()
        cut = data[: max(200, int(len(data) * 0.55))]
        stem, ext = os.path.splitext(name)
        new = f"{stem}-damaged{ext}"
        self.write_out(new, cut)
        self.log(f"DAMAGED {name} emitted as {new} ({len(cut)} of {len(data)} bytes)")
        return f"damaged copy written as {new}"

    def export_pricelist(self, store: str) -> str:
        with self.lock:
            pl = self.state["prices"].get(store)
            if not pl:
                return "unknown store"
            self.write_out(f"PRICELIST_{store}.xml", render_pricelist(store, pl, self.now()))
        self.log(f"PRICELIST export {store}")
        return f"PRICELIST_{store}.xml written"

    def status(self) -> dict:
        return {"emitted": len(self.state["emitted"]), "total": len(self.queue), "paused": self.paused,
                "sim_time": str(self.sim_now) if self.sim_now else None, "applied": {k: len(v) for k, v in self.state["applied"].items()}}


# ---------------------------------------------------------------- price list io
def parse_pricelist(data: bytes) -> dict:
    root = ET.fromstring(data)
    return {
        "taxGroups": {t.get("code"): {"ratePercent": t.get("ratePercent"), "description": t.get("description")} for t in root.findall("./TaxGroups/TaxGroup")},
        "departments": {d.get("code"): dict(d.attrib) for d in root.findall("./Departments/Department")},
        "items": {f'{i.get("code")}|{i.get("variant")}': dict(i.attrib) for i in root.findall("./Items/Item")},
    }


def render_pricelist(store: str, pl: dict, when: datetime) -> bytes:
    L = ['<?xml version="1.0" encoding="UTF-8"?>', f'<PriceList formatVersion="2.1" storeId="{store}" exported="{when.strftime(FILE_TS)}">', "  <TaxGroups>"]
    for c, t in pl["taxGroups"].items():
        L.append(f'    <TaxGroup code="{c}" ratePercent="{t["ratePercent"]}" description={quoteattr(t["description"])}/>')
    L += ["  </TaxGroups>", "  <Departments>"]
    for c, d in pl["departments"].items():
        L.append(f'    <Department code="{c}" name={quoteattr(d["name"])} defaultTaxGroup="{d["defaultTaxGroup"]}" minAge="{d["minAge"]}"/>')
    L += ["  </Departments>", "  <Items>"]
    for i in pl["items"].values():
        L.append(f'    <Item code="{i["code"]}" variant="{i["variant"]}" description={quoteattr(i["description"])} dept="{i["dept"]}" price="{i["price"]}" '
                 f'taxGroup="{i["taxGroup"]}" minAge="{i["minAge"]}" unit="{i["unit"]}" containers="{i["containers"]}" active="{i["active"]}"/>')
    L += ["  </Items>", "</PriceList>", ""]
    return "\n".join(L).encode()


# ------------------------------------------------------------------- control
def make_handler(hub: Hub):
    class H(BaseHTTPRequestHandler):
        def _send(self, obj, code=200):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/status"):
                return self._send(hub.status())
            self._send({"error": "not found"}, 404)

        def do_POST(self):
            from urllib.parse import urlparse, parse_qs
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/reemit":
                return self._send({"result": hub.reemit(q.get("file", ""))})
            if u.path == "/damage":
                return self._send({"result": hub.damage(q.get("file", ""))})
            if u.path == "/pricelist":
                return self._send({"result": hub.export_pricelist(q.get("store", ""))})
            if u.path == "/pause":
                hub.paused = True
                return self._send({"result": "paused"})
            if u.path == "/resume":
                hub.paused = False
                return self._send({"result": "resumed"})
            self._send({"error": "not found"}, 404)

        def log_message(self, *a):
            pass
    return H


def call(path: str, method="POST"):
    req = urllib.request.Request(f"http://127.0.0.1:{CONTROL_PORT}{path}", method=method)
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--source", default="../data_package/outbox")
    r.add_argument("--outbox", default="runtime/hub/outbox")
    r.add_argument("--inbox", default="runtime/hub/inbox")
    r.add_argument("--state", default="runtime/hub/sim_state.json")
    r.add_argument("--log", default="runtime/hub/simulator.log")
    r.add_argument("--day-seconds", type=float, default=60.0, help="real seconds per business day; 0 = emit everything immediately")
    r.add_argument("--no-pricelist-first", action="store_true", help="do not emit the price lists up front")
    r.add_argument("--reset", action="store_true", help="forget what was emitted and start over (clears the live outbox)")
    for n, a in (("reemit", "file"), ("damage", "file"), ("pricelist", "store")):
        s = sub.add_parser(n)
        s.add_argument(a)
    sub.add_parser("status")
    sub.add_parser("pause")
    sub.add_parser("resume")
    a = ap.parse_args()
    if a.cmd == "run":
        outbox, inbox, state = Path(a.outbox), Path(a.inbox), Path(a.state)
        state.parent.mkdir(parents=True, exist_ok=True)
        if a.reset:
            for d in (outbox, inbox):
                if d.exists():
                    shutil.rmtree(d)
            state.unlink(missing_ok=True)
        hub = Hub(Path(a.source), outbox, inbox, state, Path(a.log), a.day_seconds, not a.no_pricelist_first)
        srv = ThreadingHTTPServer(("127.0.0.1", CONTROL_PORT), make_handler(hub))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        threading.Thread(target=hub.inbox_loop, daemon=True).start()
        try:
            hub.replay()
            hub.log("idle: still watching the inbox. Ctrl+C to stop.")
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            hub.stop.set()
            hub.log("stopped")
        return
    paths = {"reemit": lambda: f"/reemit?file={a.file}", "damage": lambda: f"/damage?file={a.file}",
             "pricelist": lambda: f"/pricelist?store={a.store}", "pause": lambda: "/pause", "resume": lambda: "/resume"}
    try:
        print(json.dumps(call("/status", "GET") if a.cmd == "status" else call(paths[a.cmd]()), indent=2))
    except OSError:
        sys.exit("simulator is not running (start it with: python simulator/hub_sim.py run)")


if __name__ == "__main__":
    main()
