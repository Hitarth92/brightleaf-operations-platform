import { useState } from "react";
import { api, money, useFetch } from "./api";
import { Badge, Card, State, rowProps } from "./ui";

export default function Accounts() {
  const list = useFetch<any[]>("/api/accounts");
  const [sel, setSel] = useState<string | null>(null);
  const [month, setMonth] = useState("2026-10");
  const detail = useFetch<any>(sel ? `/api/accounts/${sel}` : null, [sel]);
  const st = useFetch<any>(sel ? `/api/accounts/${sel}/statement?month=${month}` : null, [sel, month]);
  const [pay, setPay] = useState({ paid_on: "2026-10-20", amount: "", reference: "" }); const [err, setErr] = useState<string | null>(null);
  const addPay = async () => { setErr(null); try { await api(`/api/accounts/${sel}/payments`, { json: pay }); setPay({ ...pay, amount: "", reference: "" }); list.reload(); detail.reload(); st.reload(); } catch (e: any) { setErr(e.message); } };
  const sx = st.data;
  return <div className="grid">
    <div className="banner">Business accounts are maintained at the hub terminal only (the hub rejects any account change with error E410). This screen only reads charges from the hub. Payments below are recorded in this platform only and are never sent to the hub.</div>
    <Card title="Accounts"><State loading={list.loading} error={list.error}><div className="scroll"><table><thead><tr><th>Account</th><th>Business</th><th>Store</th><th>Terms</th><th className="r">Credit limit</th><th className="r">Charges</th><th className="r">Payments</th><th className="r">Balance</th><th>Flags</th></tr></thead>
      <tbody>{list.data?.map(a => <tr key={a.account_id} {...rowProps(() => setSel(a.account_id))} style={a.account_id === sel ? { background: "var(--brand2)" } : {}}><td className="mono">{a.account_id}</td><td>{a.business_name ?? <i>unknown</i>}</td><td>{a.home_store}</td><td>{a.terms}</td><td className="r">{money(a.credit_limit)}</td><td className="r">{money(a.charges)}</td><td className="r">{money(a.payments)}</td><td className="r"><b>{money(a.balance)}</b></td>
        <td>{a.warnings.map((w: string) => <div key={w}><Badge kind="warn">{w}</Badge></div>)}</td></tr>)}</tbody></table></div></State></Card>
    {sel && <div className="grid g2">
      <Card title={`Charges and payments: ${sel}`}><State loading={detail.loading} error={detail.error}>{detail.data && <div className="scroll"><table><thead><tr><th>Date</th><th>Ref</th><th className="r">Amount</th></tr></thead><tbody>
        {detail.data.charges.map((c: any) => <tr key={c.store_id + c.seq}><td>{c.business_date}</td><td>{c.store_id} #{c.seq} {!c.has_tender && <Badge kind="warn">hub summary only</Badge>}</td><td className="r">{money(c.amount)}</td></tr>)}
        {detail.data.payments.map((p: any) => <tr key={p.id}><td>{p.paid_on}</td><td>Payment {p.reference}</td><td className="r">−{money(p.amount)}</td></tr>)}</tbody></table></div>}</State>
        <div className="row mt"><input type="date" value={pay.paid_on} onChange={e => setPay({ ...pay, paid_on: e.target.value })} /><input placeholder="Amount" style={{ width: 90 }} value={pay.amount} onChange={e => setPay({ ...pay, amount: e.target.value })} /><input placeholder="Reference" value={pay.reference} onChange={e => setPay({ ...pay, reference: e.target.value })} /><button onClick={addPay}>Record payment</button></div>
        {err && <div className="banner bad" role="alert">{err}</div>}</Card>
      <Card title="Monthly statement" right={<div className="row"><input type="month" value={month} onChange={e => setMonth(e.target.value)} /><a href={`/api/accounts/${sel}/statement?month=${month}&format=html`} target="_blank" rel="noreferrer">Printable</a></div>}>
        <State loading={st.loading} error={st.error}>{sx && <div><div>{sx.business_name ?? "Unknown account"} · {sx.month} · due {sx.due_date} ({sx.terms ?? "terms unknown"})</div>
          <table><tbody><tr><td>Opening balance</td><td className="r">{money(sx.opening_balance)}</td></tr><tr><td>Charges</td><td className="r">{money(sx.total_charges)}</td></tr><tr><td>Payments</td><td className="r">−{money(sx.total_payments)}</td></tr><tr><td><b>Closing balance</b></td><td className="r"><b>{money(sx.closing_balance)}</b></td></tr></tbody></table>
          {sx.notes.map((n: string) => <div key={n} className="expl">• {n}</div>)}</div>}</State></Card>
    </div>}
  </div>;
}
