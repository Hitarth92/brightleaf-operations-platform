#!/usr/bin/env python3
"""Draws docs/er_diagram.svg from migrations/*.sql (tables, columns, primary keys) and the relationships listed in the Mermaid block of docs/ER_DIAGRAM.md.
Pure standard library; nothing is downloaded. PNG (the size is printed above): google-chrome --headless --screenshot=docs/er_diagram.png --window-size=W,H file://.../er_diagram.svg
   python scripts/make_er_diagram.py"""
import re
from pathlib import Path
from html import escape

ROOT = Path(__file__).resolve().parent.parent
tables: dict[str, list[tuple[str, str, bool]]] = {}
pk: dict[str, set] = {}
for f in sorted((ROOT / "migrations").glob("*.sql")):
    sql = re.sub(r"--[^\n]*", "", f.read_text())
    for m in re.finditer(r"CREATE TABLE (\w+) \((.*?)\n?\);", sql, re.S):
        name, body = m.group(1), m.group(2)
        parts, depth, cur = [], 0, ""
        for ch in body:
            depth += ch == "("; depth -= ch == ")"
            if ch == "," and depth == 0: parts.append(cur); cur = ""
            else: cur += ch
        parts.append(cur)
        cols, keys = [], set()
        for p in (x.strip() for x in parts):
            if not p: continue
            if re.match(r"(PRIMARY KEY|FOREIGN KEY|UNIQUE|CHECK)", p, re.I):
                k = re.match(r"PRIMARY KEY \(([^)]*)\)", p, re.I)
                if k: keys |= {c.strip() for c in k.group(1).split(",")}
                continue
            # a line may hold several columns when the migration packs them: "store_id TEXT NOT NULL, seq BIGINT"
            toks = p.split()
            cname, ctype = toks[0], toks[1] if len(toks) > 1 else ""
            if cname.upper() in ("PRIMARY", "UNIQUE", "FOREIGN", "CHECK"): continue
            cols.append((cname, ctype.rstrip(",")))
            if "PRIMARY KEY" in p.upper(): keys.add(cname)
        tables[name], pk[name] = cols, keys
    for m in re.finditer(r"ALTER TABLE (\w+) ADD COLUMN (\w+) (\w+)", sql):
        tables[m.group(1)].append((m.group(2), m.group(3)))

rels = re.findall(r"^\s+(\w+) \|\|--(?:o\{|o\||\|\{)\s*(\w+) : (.*)$", re.search(r"```mermaid\n(.*?)```", (ROOT / "docs/ER_DIAGRAM.md").read_text(), re.S).group(1), re.M)
GROUPS = [("Reference data", ["stores", "devices", "staff", "tax_groups", "departments", "items", "business_accounts"]),
          ("Imports", ["import_files", "quarantine", "import_flags", "hub_change_results"]),
          ("Transactions", ["transactions", "transaction_lines", "transaction_taxes", "tenders", "events", "cash_drops", "gift_card_activity", "account_charges", "account_payments"]),
          ("Hub summaries", ["summaries", "summary_tenders", "summary_departments", "summary_taxes", "summary_account_charges"]),
          ("Price changes", ["change_requests", "change_items"]),
          ("Invoices and loss prevention", ["invoice_drafts", "purchases", "purchase_lines", "loss_summaries"]),
          ("Login", ["app_users", "app_sessions"])]
BW, ROW, HEAD, GAP, PAD = 250, 17, 26, 26, 24
pos: dict[str, tuple[int, int, int]] = {}
svg, x = [], PAD
for title, names in GROUPS:
    y = PAD + 30
    svg.append(f'<text x="{x}" y="{PAD + 14}" font-size="15" font-weight="700" fill="#14452f">{escape(title)}</text>')
    for n in names:
        if n not in tables: continue
        h = HEAD + ROW * len(tables[n]) + 6
        pos[n] = (x, y, h)
        y += h + GAP
    x += BW + 70
W = x
H = max(y for _, y, h in pos.values()) + 0
H = max(py + ph for (_, py, ph) in pos.values()) + PAD
lines, boxes = [], []
for a, b, label in rels:
    if a in pos and b in pos:
        ax, ay, ah = pos[a]; bx, by, bh = pos[b]
        if ax == bx:   # same column: connect on the right side with a small bracket
            sx, ex = ax + BW, bx + BW; sy, ey = ay + ah / 2, by + bh / 2; mx = ax + BW + 22
            lines.append(f'<path d="M{sx},{sy} H{mx} V{ey} H{ex}" fill="none" stroke="#6b7f75" stroke-width="1.2"/><text x="{mx + 3}" y="{(sy + ey) / 2}" font-size="9" fill="#46584f">{escape(label[:22])}</text>')
        else:
            left = bx > ax
            sx = ax + BW if left else ax; ex = bx if left else bx + BW
            sy, ey = ay + ah / 2, by + bh / 2
            lines.append(f'<path d="M{sx},{sy} C{(sx + ex) / 2},{sy} {(sx + ex) / 2},{ey} {ex},{ey}" fill="none" stroke="#6b7f75" stroke-width="1.2"/>'
                         f'<text x="{(sx + ex) / 2 - 20}" y="{(sy + ey) / 2 - 3}" font-size="9" fill="#46584f">{escape(label[:22])}</text>')
        lines.append(f'<text x="{(ax + BW + 4) if bx > ax or ax == bx else ax - 12}" y="{ay + ah / 2 - 3}" font-size="10" font-weight="700" fill="#14452f">1</text>')
for n, (px, py, h) in pos.items():
    boxes.append(f'<rect x="{px}" y="{py}" width="{BW}" height="{h}" rx="5" fill="#fff" stroke="#1f7a4d" stroke-width="1.4"/>'
                 f'<rect x="{px}" y="{py}" width="{BW}" height="{HEAD}" rx="5" fill="#1f7a4d"/><text x="{px + 8}" y="{py + 17}" font-size="13" font-weight="700" fill="#fff">{n}</text>')
    for i, (c, t) in enumerate(tables[n]):
        ty = py + HEAD + ROW * (i + 1) - 3
        key = c in pk[n]
        boxes.append(f'<text x="{px + 8}" y="{ty}" font-size="11" font-family="monospace" {"font-weight=\"700\"" if key else ""} fill="#17211c">{"🔑 " if False else ""}{escape(c)}{" (PK)" if key else ""}</text>'
                     f'<text x="{px + BW - 8}" y="{ty}" font-size="10" text-anchor="end" fill="#5a6b62">{escape(t.lower())}</text>')
out = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" font-family="Helvetica,Arial,sans-serif">'
       f'<rect width="100%" height="100%" fill="#f7faf8"/>{"".join(lines)}{"".join(boxes)}'
       f'<text x="{PAD}" y="{H - 6}" font-size="10" fill="#5a6b62">Brightleaf Market: generated from migrations/*.sql. 1 = parent side of a relationship. No foreign keys on transaction device/staff/item/department columns by design: unknown references load and are flagged.</text></svg>')
(ROOT / "docs/er_diagram.svg").write_text(out)
print(f"docs/er_diagram.svg  {W}x{H}  {len(pos)} tables, {len(lines)//2} relationships")
