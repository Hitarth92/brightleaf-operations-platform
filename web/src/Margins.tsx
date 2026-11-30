import { useState } from "react";
import { money, useFetch } from "./api";
import { Card, Meter, State } from "./ui";

export default function Margins({ stores }: { stores: string[] }) {
  const [month, setMonth] = useState("2026-10"); const [store, setStore] = useState("");
  const { data, loading, error } = useFetch<any>(`/api/margins/monthly?month=${month}${store ? `&store=${store}` : ""}`, [month, store]);
  const pct = (v: any) => (v === null || v === undefined ? "–" : `${v}%`);
  return <div className="grid">
    <Card title="Gross margin by department" right={<div className="row"><input type="month" value={month} onChange={e => e.target.value && setMonth(e.target.value)} aria-label="Month" />
      <select value={store} onChange={e => setStore(e.target.value)} aria-label="Store"><option value="">all my stores</option>{stores.map(s => <option key={s}>{s}</option>)}</select></div>}>
      <State loading={loading} error={error}>{data && <>
        {data.purchases_saved === 0 && <div className="banner">No supplier invoices have been saved yet, so no item has a cost. Capture and save invoices on the Invoices page; margins appear here for the items they cover.</div>}
        <div className="scroll"><table><thead><tr><th>Department</th><th className="r">Sales</th><th className="r">Sales with a cost</th><th>Coverage</th><th className="r">Cost of goods</th><th className="r">Gross margin</th><th className="r">Margin %</th></tr></thead>
          <tbody>{data.departments.map((d: any) => <tr key={d.dept_code}><td>{d.dept_code} {d.dept_name}</td><td className="r">{money(d.sales)}</td><td className="r">{money(d.costed_sales)}</td>
            <td><div className="row"><Meter pct={Number(d.coverage_pct ?? 0)} /> {pct(d.coverage_pct)}</div></td><td className="r">{money(d.cogs)}</td><td className="r">{Number(d.costed_sales) ? money(d.gross_margin) : "–"}</td><td className="r"><b>{pct(d.margin_pct)}</b></td></tr>)}
            <tr><td><b>Total</b></td><td className="r">{money(data.total.sales)}</td><td className="r">{money(data.total.costed_sales)}</td><td>{pct(data.total.coverage_pct)}</td><td className="r">{money(data.total.cogs)}</td><td className="r">{Number(data.total.costed_sales) ? money(data.total.gross_margin) : "–"}</td><td className="r"><b>{pct(data.total.margin_pct)}</b></td></tr></tbody></table></div>
        <p className="muted">{data.note} Cost = quantity sold × the unit cost on the latest saved invoice for that item.</p></>}</State></Card>
  </div>;
}
