import { useState } from "react";
import { money, num, useFetch } from "./api";
import { Badge, Card, Modal, State, rowProps } from "./ui";

export function TxnDetail({ store, seq, onClose }: { store: string; seq: number; onClose: () => void }) {
  const { data, loading, error } = useFetch<any>(`/api/transactions/${store}/${seq}`, [store, seq]);
  return <Modal onClose={onClose} title={`Transaction ${store} #${seq}`}><State loading={loading} error={error}>{data && (() => {
    const t = data.transaction; return <div className="grid">
      <div className="row"><Badge kind="muted">{t.txn_type}</Badge><Badge kind={t.status === "CANCELLED" ? "warn" : "ok"}>{t.status}</Badge><span>{String(t.started_local).replace("T", " ")}</span><span className="muted">register {t.device_id} ({t.channel.toLowerCase().replace("_", "-")}) | {t.staff_name} ({t.staff_id}) | shift {t.shift_no} | business date {t.business_date}</span>
        {t.original_seq && <span className="pill">refund of #{t.original_seq}</span>}</div>
      {data.flags.length > 0 && <div className="banner">{data.flags.map((f: any, i: number) => <div key={i}><b>{f.kind}</b>: {f.detail}</div>)}</div>}
      {data.lines.length > 0 && <div className="scroll"><table><thead><tr><th>#</th><th>Item</th><th>Dept</th><th className="r">Qty</th><th className="r">Unit</th><th className="r">Amount</th><th>Tax</th></tr></thead>
        <tbody>{data.lines.map((l: any) => <tr key={l.line_no} style={l.is_void ? { textDecoration: "line-through", opacity: .6 } : {}}><td>{l.line_no}</td><td>{l.description} <span className="muted mono">{l.item_code ?? "keyed"}</span> {l.is_void && <Badge kind="warn">void</Badge>}</td><td>{l.dept_code}</td><td className="r">{num(l.qty, 3)}</td><td className="r">{money(l.unit_price)}</td><td className="r">{money(l.amount)}</td><td>{l.tax_group}</td></tr>)}</tbody></table></div>}
      {data.gift_cards.map((g: any, i: number) => <div key={i} className="pill">Gift card {g.action.toLowerCase()} ····{g.card_last4}: {money(g.amount)} (not a sale)</div>)}
      {data.cash_drop && <div className="pill">Cash drop envelope {data.cash_drop.envelope_no}: {money(data.cash_drop.amount)} ({data.cash_drop.status})</div>}
      <div className="row">{data.taxes.map((x: any) => <span key={x.tax_group} className="pill">{x.tax_group}: {money(x.taxable)} → tax {money(x.tax)}</span>)}</div>
      <div className="row"><b>Net {money(t.net)}</b><b>Tax {money(t.tax)}</b><b>Gift loads {money(t.gift_card_loads)}</b><b>Total {money(t.grand_total)}</b></div>
      {data.tenders.length > 0 && <table><thead><tr><th>Tender</th><th>Detail</th><th className="r">Amount</th></tr></thead><tbody>{data.tenders.map((x: any) => <tr key={x.tender_no}><td>{x.tender_type}</td><td className="muted">{[x.card_type, x.last4 && "····" + x.last4, x.wallet, x.account_id, x.tendered && `tendered ${money(x.tendered)} change ${money(x.change_given)}`].filter(Boolean).join(" ")}</td><td className="r">{money(x.amount)}</td></tr>)}</tbody></table>}
    </div>; })()}</State></Modal>;
}

export default function Transactions({ initial }: { initial?: { store: string; seq: number } | null }) {
  const [f, setF] = useState<any>({ store: "", date_from: "", date_to: "", dept: "", tender: "", event_type: "", q: "", status: "" });
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<{ store: string; seq: number } | null>(initial ?? null);
  const qs = Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");
  const { data, loading, error } = useFetch<any>(`/api/transactions?${qs}&limit=50&offset=${page * 50}`, [qs, page]);
  const depts = useFetch<any[]>("/api/departments");
  const set = (k: string, v: string) => { setF({ ...f, [k]: v }); setPage(0); };
  return <div className="grid">
    <Card title="Search transactions"><div className="bar">
      <select value={f.store} onChange={e => set("store", e.target.value)} aria-label="Store"><option value="">All stores</option><option>BL01</option><option>BL02</option></select>
      <label>From <input type="date" value={f.date_from} onChange={e => set("date_from", e.target.value)} /></label>
      <label>To <input type="date" value={f.date_to} onChange={e => set("date_to", e.target.value)} /></label>
      <select value={f.dept} onChange={e => set("dept", e.target.value)} aria-label="Department"><option value="">Any department</option>{depts.data?.map((d: any) => <option key={d.code} value={d.code}>{d.code} {d.name}</option>)}</select>
      <select value={f.tender} onChange={e => set("tender", e.target.value)} aria-label="Tender"><option value="">Any tender</option>{["CASH", "CARD", "MOBILE", "GIFT", "ACCOUNT"].map(t => <option key={t}>{t}</option>)}</select>
      <select value={f.event_type} onChange={e => set("event_type", e.target.value)} aria-label="Event"><option value="">Any event</option>{["void_line", "cancelled", "refund", "no_sale", "cash_drop", "cash_drop_cancelled"].map(t => <option key={t} value={t}>{t.replace("_", " ")}</option>)}</select>
      <input placeholder="Search seq, staff, register, item…" value={f.q} onChange={e => set("q", e.target.value)} style={{ flex: 1, minWidth: 200 }} />
    </div>
    <State loading={loading && !data} error={error} empty={!!data && data.rows.length === 0} emptyText="No transactions match these filters. Clear one to widen the search.">{data && <>
      <div className="muted mb">{num(data.total)} transaction(s)</div>
      <div className="scroll tall"><table><thead><tr><th>Store</th><th>Seq</th><th>Time</th><th>Type</th><th>Register</th><th>Staff</th><th>Tender</th><th className="r">Net</th><th className="r">Total</th></tr></thead>
        <tbody>{data.rows.map((t: any) => <tr key={t.store_id + t.seq} {...rowProps(() => setOpen({ store: t.store_id, seq: t.seq }))}>
          <td>{t.store_id}</td><td className="mono">{t.seq}</td><td>{String(t.started_local).replace("T", " ").slice(0, 16)}</td><td>{t.txn_type}{t.status === "CANCELLED" && <> <Badge kind="warn">cancelled</Badge></>}{t.is_flagged && <> <Badge kind="warn">flag</Badge></>}</td>
          <td>{t.device_id}</td><td>{t.staff_id}</td><td>{t.tenders}</td><td className="r">{money(t.net)}</td><td className="r">{money(t.grand_total)}</td></tr>)}</tbody></table></div>
      <div className="row mt"><button className="ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button><span>Page {page + 1} of {Math.max(1, Math.ceil(data.total / 50))}</span><button className="ghost" disabled={(page + 1) * 50 >= data.total} onClick={() => setPage(page + 1)}>Next</button></div></>}
    </State></Card>
    {open && <TxnDetail store={open.store} seq={open.seq} onClose={() => setOpen(null)} />}
  </div>;
}
