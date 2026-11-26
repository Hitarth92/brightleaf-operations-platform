import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { money, num, useFetch, useLive } from "./api";
import { Badge, Card, State, Stat, rowProps, statusKind } from "./ui";

const evLabel: Record<string, string> = { VOID_LINE: "Voided line", CANCELLED: "Cancelled sale", REFUND: "Refund", NO_SALE: "No-sale", CASH_DROP: "Cash drop", CASH_DROP_CANCELLED: "Cash drop cancelled" };

export default function Dashboard({ store, date, openTxn }: { store: string; date: string; openTxn: (s: string, q: number) => void }) {
  const { data, loading, error, reload } = useFetch<any>(store && date ? `/api/dashboard?store=${store}&date=${date}` : null, [store, date]);
  useLive(reload);
  if (!date) return <State empty emptyText="No data has been imported yet. Start the hub simulator, then pick a date.">{null}</State>;
  return <State loading={loading && !data} error={error} empty={!!data && data.headline.transactions === 0 && !data.watch.length} emptyText="No transactions for this store on this date.">
    {data && <div className="grid">
      {data.data_quality.incomplete_files.length > 0 && <div className="banner">Data for this day is incomplete: {data.data_quality.incomplete_files.map((f: any) => f.file_name).join(", ")} was damaged or partial, so totals are understated. <a href="#reconciliation">See reconciliation</a>.</div>}
      {data.data_quality.flagged_transactions > 0 && <div className="muted">{data.data_quality.flagged_transactions} transaction(s) today carry a data flag (unknown item, device, department or account).</div>}
      <div className="grid g4">
        <Card><Stat label="Total sales (net)" value={money(data.headline.total_sales)} /></Card>
        <Card><Stat label="Counter" value={money(data.headline.counter_sales)} /></Card>
        <Card><Stat label="Self-checkout" value={money(data.headline.self_checkout_sales)} /></Card>
        <Card><Stat label="Transactions" value={num(data.headline.transactions)} sub={`${data.headline.sales_count} sales, ${data.headline.refund_count} refunds`} /></Card>
        <Card><Stat label="Average basket" value={money(data.headline.average_basket)} sub="net sales / completed sales" /></Card>
        <Card><Stat label="Gift card loads" value={money(data.headline.gift_card_loads)} sub={`${data.headline.gift_card_load_count} load(s), not sales`} /></Card>
      </div>
      <div className="grid g2">
        <Card title="Sales by hour (net)">
          <div style={{ height: 240 }}><ResponsiveContainer><BarChart data={data.hourly.map((h: any) => ({ hour: `${String(h.h).padStart(2, "0")}:00`, net: Number(h.net), n: h.n }))}>
            <CartesianGrid strokeDasharray="3 3" stroke="var(--line)" /><XAxis dataKey="hour" tick={{ fontSize: 12 }} /><YAxis tick={{ fontSize: 12 }} />
            <Tooltip formatter={(v: any, k: any, p: any) => [`${money(v)} (${p.payload.n} txns)`, "Net"]} /><Bar dataKey="net" fill="var(--brand)" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div>
        </Card>
        <Card title="Tenders"><div className="scroll"><table><thead><tr><th>Tender</th><th className="r">Count</th><th className="r">Amount</th></tr></thead>
          <tbody>{data.tenders.map((t: any) => <tr key={t.tender_type}><td>{t.tender_type}</td><td className="r">{t.n}</td><td className="r">{money(t.amount)}</td></tr>)}</tbody></table></div></Card>
      </div>
      <Card title="Departments"><div className="scroll"><table><thead><tr><th>Dept</th><th>Name</th><th className="r">Qty</th><th className="r">Sales</th></tr></thead>
        <tbody>{data.departments.map((d: any) => <tr key={d.dept_code}><td>{d.dept_code}</td><td>{d.name} {!d.is_known && <Badge kind="warn">unknown</Badge>}</td><td className="r">{num(d.qty, 3)}</td><td className="r">{money(d.amount)}</td></tr>)}</tbody></table></div></Card>
      <Card title="Watch list (newest first)"><State empty={!data.watch.length} emptyText="No voids, cancellations, refunds, no-sales or cash drops on this day."><div className="scroll"><table><thead><tr><th>Time</th><th>Event</th><th>Register</th><th>Staff</th><th className="r">Amount</th><th>Txn</th></tr></thead>
        <tbody>{data.watch.map((w: any, i: number) => <tr key={i} {...rowProps(() => openTxn(store, w.seq))}>
          <td>{String(w.occurred_local).slice(11, 16)}</td><td><Badge kind={w.event_type.includes("CANCEL") || w.event_type === "VOID_LINE" ? "warn" : "muted"}>{evLabel[w.event_type] ?? w.event_type}</Badge> <span className="muted">{w.detail}</span></td>
          <td>{w.device_id}</td><td>{w.staff_name} <span className="muted">({w.staff_id})</span></td><td className="r">{Number(w.amount) ? money(w.amount) : ""}</td><td className="mono">{w.seq}</td></tr>)}</tbody></table></div></State></Card>
    </div>}
  </State>;
}
