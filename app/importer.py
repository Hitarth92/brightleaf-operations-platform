"""Idempotent file importer.

Rules
- Outbox files are only ever read. Nothing is deleted, moved, renamed or locked.
- A file is identified by (name, sha256). Identical content under another name is a DUPLICATE_FILE.
- A transaction is identified by (store_id, seq). Re-delivered transactions are counted as duplicates;
  if the content differs from what we hold, the conflict is flagged and the first version is kept.
- Unparseable files are quarantined; processing continues. A damaged TLOG is salvaged: only fully
  closed transactions are loaded, flagged, and the store-day is marked for review.
- One database transaction per file, with the audit row written in the same transaction.
"""
from __future__ import annotations
import hashlib
import json
import logging
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from . import db
from .model import Batch, Summary, Txn
from .money import ParseError, TAX_RATES, tax_for
from .parsers import registry, tlog_v2

log = logging.getLogger("importer")


@dataclass
class Result:
    file: str
    status: str
    kind: str | None = None
    accepted: int = 0
    duplicates: int = 0
    flagged: int = 0
    reason: str | None = None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_hash(t: Txn) -> str:
    """Hash of the business content of a transaction (not of the file it came in)."""
    def d(x):
        return str(x) if isinstance(x, Decimal) else x
    payload = [t.seq, t.txn_type, t.status, t.device, t.staff, t.shift, str(t.started), t.original_seq,
               [(l.line_no, l.item_code, l.variant, l.dept_code, d(l.qty), d(l.unit_price), d(l.amount), l.is_void) for l in t.lines],
               [(g.line_no, g.action, d(g.amount)) for g in t.gift_loads],
               [(x.tax_group, d(x.taxable), d(x.tax)) for x in t.taxes],
               [(x.tender_type, d(x.amount)) for x in t.tenders],
               (d(t.totals.grand) if t.totals else None),
               ((d(t.cash_drop.amount), t.cash_drop.cancelled) if t.cash_drop else None)]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def check_tax(t: Txn) -> list[tuple[str, str]]:
    """Tax per transaction and tax group, rounded half up, recomputed from the lines and compared with what the file states."""
    out = []
    if t.status != "COMPLETED" or t.txn_type not in ("SALE", "REFUND"):
        return out
    taxable: dict[str, Decimal] = {}
    for l in t.lines:
        if not l.is_void and l.tax_group:
            taxable[l.tax_group] = taxable.get(l.tax_group, Decimal(0)) + l.amount
    stated = {x.tax_group: x for x in t.taxes}
    for g, base in taxable.items():
        rate = TAX_RATES.get(g)
        if rate is None:
            out.append(("UNKNOWN_TAX_GROUP", f"tax group {g} is not a known tax group"))
        elif g not in stated or stated[g].taxable != base or stated[g].tax != tax_for(base, rate):
            s = stated.get(g)
            out.append(("TAX_MISMATCH", f"{g}: lines give taxable {base} and tax {tax_for(base, rate)}, file states {s.taxable if s else 'none'} / {s.tax if s else 'none'}"))
    for g, x in stated.items():                       # tax stated for a group that has no taxable lines
        if g not in taxable and (x.taxable != 0 or x.tax != 0):
            out.append(("TAX_MISMATCH", f"{g}: file states taxable {x.taxable} / tax {x.tax} but no taxable lines"))
    return out


def channel_of(device: str) -> str:
    return "COUNTER" if device.startswith("R") else "SELF_CHECKOUT" if device.startswith("K") else "UNKNOWN"


class Importer:
    def import_path(self, path: Path) -> Result:
        name = path.name
        try:
            data = path.read_bytes()
        except OSError as e:
            return Result(name, "SKIPPED", reason=f"unreadable now, will retry: {e}")
        digest = sha256(data)
        with db.tx() as c:
            if c.execute("SELECT 1 FROM import_files WHERE file_name=%s AND sha256=%s", (name, digest)).fetchone():
                return Result(name, "ALREADY_SEEN")
            return self._import(c, name, data, digest)

    # ------------------------------------------------------------------ core
    def _import(self, c, name: str, data: bytes, digest: str) -> Result:
        try:
            kind, fmt = registry.sniff(data)
        except ParseError as e:
            return self._quarantine(c, name, data, digest, registry.kind_from_name(name), None, str(e))
        parsed, salvaged = None, False
        try:
            parsed = registry.parse(kind, fmt, data)
        except ParseError as e:
            if kind == "TLOG" and fmt == "v2":
                try:
                    parsed, salvaged = tlog_v2.salvage(data), True
                except ParseError:
                    pass
            if parsed is None:
                return self._quarantine(c, name, data, digest, kind, fmt, str(e))
            damage = str(e)

        twin = c.execute("SELECT file_name FROM import_files WHERE sha256=%s AND status IN ('LOADED','PARTIAL','QUARANTINED') LIMIT 1", (digest,)).fetchone()
        if twin and not salvaged:
            n = len(parsed.txns) if isinstance(parsed, Batch) else 0
            fid = self._audit(c, name, kind, fmt, data, digest, parsed, "DUPLICATE_FILE", f"identical content to {twin['file_name']}", dup=n)
            return Result(name, "DUPLICATE_FILE", kind, duplicates=n, reason=f"identical to {twin['file_name']}")

        if kind == "TLOG":
            return self._load_tlog(c, name, data, digest, fmt, parsed, salvaged, damage if salvaged else None)
        if kind in ("SHIFT", "EOD"):
            return self._load_summary(c, name, data, digest, fmt, parsed)
        if kind == "PRICELIST":
            return self._load_pricelist(c, name, data, digest, fmt, parsed)
        return self._load_change_result(c, name, data, digest, fmt, parsed)

    def _audit(self, c, name, kind, fmt, data, digest, parsed, status, reason=None, acc=0, dup=0, flag=0, rej=0) -> int:
        store = getattr(parsed, "store_id", None)
        bdate = getattr(parsed, "business_date", None)
        bseq = getattr(parsed, "batch_seq", None)
        created = getattr(parsed, "created", None)
        row = c.execute("""INSERT INTO import_files(file_name,file_kind,format_version,sha256,size_bytes,store_id,business_date,batch_seq,
                           hub_created_at,status,reason,rows_accepted,rows_duplicate,rows_flagged,rows_rejected)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                        (name, kind, fmt, digest, len(data), store, bdate, bseq, created, status, reason, acc, dup, flag, rej)).fetchone()
        return row["id"]

    def _quarantine(self, c, name, data, digest, kind, fmt, reason) -> Result:
        fid = self._audit(c, name, kind or "UNKNOWN", fmt, data, digest, None, "QUARANTINED", reason)
        c.execute("INSERT INTO quarantine(import_file_id,file_name,sha256,scope,reason) VALUES (%s,%s,%s,'FILE',%s)", (fid, name, digest, reason))
        log.warning("quarantined %s: %s", name, reason)
        return Result(name, "QUARANTINED", kind, reason=reason)

    # --------------------------------------------------------------- TLOG
    def _load_tlog(self, c, name, data, digest, fmt, b: Batch, salvaged: bool, damage: str | None) -> Result:
        status = "QUARANTINED" if salvaged else ("PARTIAL" if b.bad_records else "LOADED")
        reason = None
        if salvaged:
            reason = f"damaged file ({damage}); salvaged {len(b.txns)} of {b.record_count} transactions"
        elif b.bad_records:
            reason = f"{len(b.bad_records)} record(s) rejected: " + "; ".join(f"{r} ({m})" for r, m in b.bad_records)
        elif len(b.txns) != b.record_count:
            reason = f"header recordCount {b.record_count} != {len(b.txns)} transactions"
        fid = self._audit(c, name, "TLOG", fmt, data, digest, b, status, reason)
        if salvaged:
            c.execute("INSERT INTO quarantine(import_file_id,file_name,sha256,scope,reason) VALUES (%s,%s,%s,'FILE',%s)", (fid, name, digest, reason))
        for ref, msg in b.bad_records:
            c.execute("INSERT INTO quarantine(import_file_id,file_name,sha256,scope,record_ref,reason) VALUES (%s,%s,%s,'RECORD',%s,%s)", (fid, name, digest, ref, msg))
        accepted = dup = 0
        flagged: set[int] = set()
        known_dev = {r["device_id"] for r in c.execute("SELECT device_id FROM devices WHERE store_id=%s AND is_known", (b.store_id,))}
        known_staff = {r["staff_id"] for r in c.execute("SELECT staff_id FROM staff WHERE store_id=%s AND is_known", (b.store_id,))}
        accts = {r["account_id"]: r["status"] for r in c.execute("SELECT account_id,status FROM business_accounts")}

        def flag(seq, kind, detail, sev="WARN"):
            c.execute("""INSERT INTO import_flags(import_file_id,store_id,txn_seq,kind,severity,detail) VALUES (%s,%s,%s,%s,%s,%s)
                         ON CONFLICT DO NOTHING""", (fid, b.store_id, seq, kind, sev, detail))
            if seq is not None:
                flagged.add(seq)

        for t in b.txns:
            h = canonical_hash(t)
            row = c.execute("""INSERT INTO transactions(store_id,seq,business_date,txn_type,status,device_id,staff_id,shift_no,started_local,ended_local,
                               original_seq,net,tax,gift_card_loads,grand_total,channel,source_file_id,source_format,content_hash)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (store_id,seq) DO NOTHING RETURNING seq""",
                            (b.store_id, t.seq, b.business_date, t.txn_type, t.status, t.device, t.staff, t.shift, t.started, t.ended,
                             t.original_seq, *(( t.totals.net, t.totals.tax, t.totals.gift_card_loads, t.totals.grand) if t.totals else (0, 0, 0, 0)),
                             channel_of(t.device), fid, fmt, h)).fetchone()
            if row is None:
                dup += 1
                old = c.execute("SELECT content_hash FROM transactions WHERE store_id=%s AND seq=%s", (b.store_id, t.seq)).fetchone()
                if old and old["content_hash"] != h:
                    flag(t.seq, "DUPLICATE_CONFLICT", f"seq {t.seq} re-delivered in {name} with different content; first version kept", "ERROR")
                continue
            accepted += 1
            self._children(c, b, t, flag, known_dev, known_staff, accts)
        if salvaged:
            for t in b.txns:
                flag(t.seq, "SALVAGED", f"loaded from damaged file {name}")
        c.execute("UPDATE import_files SET rows_accepted=%s,rows_duplicate=%s,rows_flagged=%s,rows_rejected=%s WHERE id=%s",
                  (accepted, dup, len(flagged), len(b.bad_records), fid))
        self._refresh_flags(c, b.store_id)
        return Result(name, status, "TLOG", accepted, dup, len(flagged), reason)

    def _children(self, c, b: Batch, t: Txn, flag, known_dev, known_staff, accts) -> None:
        s, q = b.store_id, t.seq
        if t.device not in known_dev:
            c.execute("INSERT INTO devices(store_id,device_id,device_type,display_name,is_known) VALUES (%s,%s,'UNKNOWN',%s,false) ON CONFLICT DO NOTHING",
                      (s, t.device, f"Unregistered {t.device}"))
            flag(q, "UNKNOWN_DEVICE", f"device {t.device} is not in master/devices.csv")
        if t.staff not in known_staff:
            c.execute("INSERT INTO staff(store_id,staff_id,name,role,is_known) VALUES (%s,%s,%s,'Unknown',false) ON CONFLICT DO NOTHING", (s, t.staff, f"Unknown {t.staff}"))
            flag(q, "UNKNOWN_STAFF", f"staff {t.staff} is not in master/staff.csv")
        for l in t.lines:
            c.execute("""INSERT INTO transaction_lines(store_id,seq,line_no,item_code,variant,description,dept_code,qty,unit_price,amount,tax_group,is_void,flag)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (s, q, l.line_no, l.item_code, l.variant, l.description, l.dept_code, l.qty, l.unit_price, l.amount, l.tax_group, l.is_void,
                       "AMOUNT_MISMATCH" if l.amount_recomputed_mismatch else None))
            if l.amount_recomputed_mismatch:
                flag(q, "LINE_AMOUNT_MISMATCH", f"line {l.line_no}: qty x unit price != amount")
            if l.is_void:
                c.execute("""INSERT INTO events(store_id,seq,line_no,event_type,business_date,occurred_local,device_id,staff_id,amount,detail)
                             VALUES (%s,%s,%s,'VOID_LINE',%s,%s,%s,%s,%s,%s)""", (s, q, l.line_no, b.business_date, t.started, t.device, t.staff, l.amount, l.description))
        for g in t.gift_loads:
            c.execute("INSERT INTO gift_card_activity(store_id,seq,line_no,action,card_last4,amount) VALUES (%s,%s,%s,%s,%s,%s)", (s, q, g.line_no, g.action, g.card_last4, g.amount))
        for x in t.taxes:
            c.execute("INSERT INTO transaction_taxes(store_id,seq,tax_group,taxable,tax) VALUES (%s,%s,%s,%s,%s)", (s, q, x.tax_group, x.taxable, x.tax))
        for i, x in enumerate(t.tenders, 1):
            c.execute("""INSERT INTO tenders(store_id,seq,tender_no,tender_type,amount,tendered,change_given,card_type,last4,auth,wallet,gift_card_last4,account_id)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                      (s, q, i, x.tender_type, x.amount, x.tendered, x.change, x.card_type, x.last4, x.auth, x.wallet, x.gift_card_last4, x.account_id))
            if x.tender_type == "ACCOUNT" and x.account_id:
                c.execute("""INSERT INTO account_charges(store_id,seq,account_id,amount,business_date,source) VALUES (%s,%s,%s,%s,%s,'TENDER') ON CONFLICT DO NOTHING""",
                          (s, q, x.account_id, x.amount, b.business_date))
                st = accts.get(x.account_id)
                if st is None:
                    flag(q, "UNKNOWN_ACCOUNT", f"account {x.account_id} is not in business_accounts.csv")
                elif st != "ACTIVE":
                    flag(q, "ACCOUNT_NOT_ACTIVE", f"account {x.account_id} is {st} but was charged {x.amount}")
        if t.cash_drop:
            c.execute("INSERT INTO cash_drops(store_id,seq,envelope_no,amount,status) VALUES (%s,%s,%s,%s,%s)",
                      (s, q, t.cash_drop.envelope, t.cash_drop.amount, "CANCELLED" if t.cash_drop.cancelled else "OK"))
        # watch-list events
        ev = None
        if t.status == "CANCELLED" and t.txn_type == "SALE":
            ev = ("CANCELLED", t.totals.grand if t.totals else Decimal(0))
        elif t.txn_type == "REFUND" and t.status == "COMPLETED":
            ev = ("REFUND", t.totals.grand if t.totals else Decimal(0))
        elif t.txn_type == "NO_SALE":
            ev = ("NO_SALE", Decimal(0))
        elif t.txn_type == "CASH_DROP" and t.cash_drop:
            ev = ("CASH_DROP_CANCELLED" if t.cash_drop.cancelled else "CASH_DROP", t.cash_drop.amount)
        if ev:
            c.execute("""INSERT INTO events(store_id,seq,event_type,business_date,occurred_local,device_id,staff_id,amount,detail)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (s, q, ev[0], b.business_date, t.started, t.device, t.staff, ev[1],
                                                                  f"orig {t.original_seq}" if t.original_seq else None))
        for kind, detail in check_tax(t):
            flag(q, kind, detail)
        if t.status == "COMPLETED" and t.txn_type in ("SALE", "REFUND") and t.totals:
            tsum = sum((x.amount for x in t.tenders), Decimal(0))
            if not t.tenders and t.totals.grand != 0:
                flag(q, "NO_TENDER", f"completed {t.txn_type.lower()} with total {t.totals.grand} has no tender")
            elif t.tenders and tsum != t.totals.grand:
                flag(q, "TENDER_MISMATCH", f"tenders {tsum} != total {t.totals.grand}")

    # ---------------------------------------------- flags needing reference data
    def _refresh_flags(self, c, store_id: str) -> None:
        """Flags that depend on reference data (price list) or on other transactions (refund originals).
        Safe to re-run: flags are de-duplicated by a unique index."""
        if c.execute("SELECT 1 FROM items WHERE store_id=%s LIMIT 1", (store_id,)).fetchone():
            c.execute("""INSERT INTO import_flags(store_id,txn_seq,kind,severity,detail)
                         SELECT DISTINCT l.store_id,l.seq,'UNKNOWN_ITEM','WARN','item '||l.item_code||'/'||COALESCE(l.variant,'')||' '||COALESCE(l.description,'')||' not in price list'
                         FROM transaction_lines l
                         WHERE l.store_id=%s AND l.item_code IS NOT NULL
                           AND NOT EXISTS (SELECT 1 FROM items i WHERE i.store_id=l.store_id AND i.code=l.item_code AND i.variant=COALESCE(l.variant,'000'))
                         ON CONFLICT DO NOTHING""", (store_id,))
            c.execute("""INSERT INTO import_flags(store_id,txn_seq,kind,severity,detail)
                         SELECT DISTINCT l.store_id,l.seq,'UNKNOWN_DEPT','WARN','department '||l.dept_code||' is not a known department'
                         FROM transaction_lines l
                         WHERE l.store_id=%s AND l.dept_code NOT IN (SELECT code FROM departments)
                         ON CONFLICT DO NOTHING""", (store_id,))
        c.execute("""INSERT INTO import_flags(store_id,txn_seq,kind,severity,detail)
                     SELECT t.store_id,t.seq,'REFUND_NO_ORIGINAL','WARN','refund references original seq '||t.original_seq||' which does not exist'
                     FROM transactions t WHERE t.store_id=%s AND t.txn_type='REFUND' AND t.original_seq IS NOT NULL
                       AND NOT EXISTS (SELECT 1 FROM transactions o WHERE o.store_id=t.store_id AND o.seq=t.original_seq)
                     ON CONFLICT DO NOTHING""", (store_id,))
        c.execute("UPDATE transactions t SET is_flagged=true WHERE store_id=%s AND NOT is_flagged AND EXISTS (SELECT 1 FROM import_flags f WHERE f.store_id=t.store_id AND f.txn_seq=t.seq)", (store_id,))

    # ------------------------------------------------------------ summaries
    def _load_summary(self, c, name, data, digest, fmt, s: Summary) -> Result:
        fid = self._audit(c, name, s.kind, fmt, data, digest, s, "LOADED")
        c.execute("UPDATE import_files SET store_id=%s,business_date=%s,hub_created_at=%s WHERE id=%s", (s.store_id, s.business_date, s.closed, fid))
        ex = s.exceptions
        row = c.execute("""INSERT INTO summaries(kind,store_id,business_date,shift_no,closed_local,transactions,net_sales,tax,gift_card_loads,grand_total,
                           gift_load_count,drop_count,drop_amount,drops_cancelled,line_voids,line_void_amount,cancelled_txns,cancelled_amount,refunds,refund_amount,no_sales,
                           opening_float,counted_cash,source_file_id)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (kind,store_id,business_date,shift_no) DO NOTHING RETURNING id""",
                        (s.kind, s.store_id, s.business_date, s.shift_no, s.closed,
                         *((int(s.totals["transactions"]), s.totals["net"], s.totals["tax"], s.totals["gift"], s.totals["grand"]) if s.totals else (None,) * 5),
                         s.gift_load_count, s.drop_count, s.drop_amount, s.drops_cancelled,
                         ex.get("lineVoids"), ex.get("lineVoidAmount"), ex.get("cancelledTransactions"), ex.get("cancelledAmount"),
                         ex.get("refunds"), ex.get("refundAmount"), ex.get("noSales"), s.opening_float, s.counted_cash, fid)).fetchone()
        if row is None:
            c.execute("UPDATE import_files SET status='DUPLICATE_FILE',reason='summary for this store/day/shift already loaded',rows_duplicate=1 WHERE id=%s", (fid,))
            return Result(name, "DUPLICATE_FILE", s.kind, duplicates=1)
        sid = row["id"]
        for k, (n, a) in s.tenders.items():
            c.execute("INSERT INTO summary_tenders VALUES (%s,%s,%s,%s)", (sid, k, n, a))
        for k, (nm, qy, a) in s.departments.items():
            c.execute("INSERT INTO summary_departments VALUES (%s,%s,%s,%s,%s)", (sid, k, nm, qy, a))
        for k, (tx_, a) in s.taxes.items():
            c.execute("INSERT INTO summary_taxes VALUES (%s,%s,%s,%s)", (sid, k, tx_, a))
        for acc, seq, a in s.account_charges:
            c.execute("INSERT INTO summary_account_charges VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING", (sid, acc, seq, a))
            c.execute("""INSERT INTO account_charges(store_id,seq,account_id,amount,business_date,source) VALUES (%s,%s,%s,%s,%s,'SUMMARY') ON CONFLICT DO NOTHING""",
                      (s.store_id, seq, acc, a, s.business_date))
        c.execute("UPDATE import_files SET rows_accepted=1 WHERE id=%s", (fid,))
        return Result(name, "LOADED", s.kind, accepted=1)

    # ----------------------------------------------------------- price list
    def _load_pricelist(self, c, name, data, digest, fmt, p) -> Result:
        fid = self._audit(c, name, "PRICELIST", fmt, data, digest, None, "LOADED")
        c.execute("UPDATE import_files SET store_id=%s,hub_created_at=%s WHERE id=%s", (p.store_id, p.exported, fid))
        for code, (rate, desc) in p.tax_groups.items():
            c.execute("INSERT INTO tax_groups VALUES (%s,%s,%s) ON CONFLICT (code) DO UPDATE SET rate_percent=EXCLUDED.rate_percent", (code, rate, desc))
        for code, (nm, tg, age) in p.departments.items():
            c.execute("""INSERT INTO departments(code,name,default_tax_group,min_age) VALUES (%s,%s,%s,%s)
                         ON CONFLICT (code) DO UPDATE SET name=EXCLUDED.name,default_tax_group=EXCLUDED.default_tax_group,min_age=EXCLUDED.min_age""", (code, nm, tg, age))
        for i in p.items:
            c.execute("""INSERT INTO items(store_id,code,variant,description,dept_code,price,tax_group,min_age,unit,containers,active)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                         ON CONFLICT (store_id,code,variant) DO UPDATE SET description=EXCLUDED.description,dept_code=EXCLUDED.dept_code,price=EXCLUDED.price,
                         tax_group=EXCLUDED.tax_group,min_age=EXCLUDED.min_age,unit=EXCLUDED.unit,containers=EXCLUDED.containers,active=EXCLUDED.active,updated_at=now()""",
                      (p.store_id, i.code, i.variant, i.description, i.dept_code, i.price, i.tax_group, i.min_age, i.unit, i.containers, i.active))
        c.execute("UPDATE import_files SET rows_accepted=%s WHERE id=%s", (len(p.items), fid))
        self._refresh_flags(c, p.store_id)
        return Result(name, "LOADED", "PRICELIST", accepted=len(p.items))

    # ------------------------------------------------------------ ACK / REJ
    def _load_change_result(self, c, name, data, digest, fmt, r) -> Result:
        fid = self._audit(c, name, r.kind, fmt, data, digest, None, "LOADED")
        c.execute("UPDATE import_files SET store_id=%s,hub_created_at=%s WHERE id=%s", (r.store_id, r.processed, fid))
        items = [dict(code=i.code, variant=i.variant, action=i.action, result=i.result, errorCode=i.error_code, message=i.message) for i in r.items]
        row = c.execute("""INSERT INTO hub_change_results(store_id,change_id,kind,result,processed_local,error_code,message,items,source_file_id)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
                        (r.store_id, r.change_id, r.kind, r.result, r.processed, r.error_code, r.message, json.dumps(items), fid)).fetchone()
        c.execute("UPDATE import_files SET rows_accepted=%s,rows_duplicate=%s WHERE id=%s", (1 if row else 0, 0 if row else 1, fid))
        if row:
            from . import prices
            prices.apply_hub_result(c, r.store_id, r.change_id, r.kind, r.result, r.error_code, r.message, items)
        return Result(name, "LOADED", r.kind, accepted=1 if row else 0)
