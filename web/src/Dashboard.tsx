import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { money, num, useFetch, useLive } from "./api";
import { Badge, Card, Meter, State, Stat, rowProps } from "./ui";

const evLabel: Record<string, string> = { VOID_LINE: "Voided line", CANCELLED: "Cancelled sale", REFUND: "Refund", NO_SALE: "No-sale", CASH_DROP: "Cash drop", CASH_DROP_CANCELLED: "Cash drop cancelled" };

const compact = (v: number) => (v >= 1000 ? `$${(v / 1000).toFixed(v % 1000 ? 1 : 0)}K` : `$${v}`);
const pct = (part: number, whole: number) => (whole > 0 ? (part / whole) * 100 : 0);

/** Tooltip: the value leads, the label follows. Same content is in the table view, so nothing is gated on hover. */
function HourTip({ active, payload }: any) {
  if (!active || !payload?.length) return null;
  const p = payload[0].payload;
  return <div className="tip"><b>{money(p.net)}</b><div>{p.hour} · {p.n} transaction{p.n === 1 ? "" : "s"}</div></div>;
}

export default function Dashboard({ store, date, openTxn }: { store: string; date: string; openTxn: (s: string, q: number) => void }) {
  const { data, loading, error, reload } = useFetch<any>(store && date ? `/api/dashboard?store=${store}&date=${date}` : null, [store, date]);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [deptSort, setDeptSort] = useState<"code" | "sales">("code");
  const [evFilter, setEvFilter] = useState<string>("");
  useLive(reload);

  const hourly = useMemo(() => (data?.hourly ?? []).map((h: any) => ({ hour: `${String(h.h).padStart(2, "0")}:00`, net: Number(h.net), n: h.n })), [data]);
  const peak = useMemo(() => hourly.reduce((best: number, h: any, i: number) => (h.net > (hourly[best]?.net ?? -1) ? i : best), 0), [hourly]);
  const tenderTotal = useMemo(() => (data?.tenders ?? []).reduce((s: number, t: any) => s + Number(t.amount), 0), [data]);
  const depts = useMemo(() => {
    const rows = [...(data?.departments ?? [])];
    if (deptSort === "sales") rows.sort((a: any, b: any) => Number(b.amount) - Number(a.amount));
    return rows;
  }, [data, deptSort]);
  const deptMax = useMemo(() => Math.max(0, ...(data?.departments ?? []).map((d: any) => Number(d.amount))), [data]);
  const evCounts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const w of data?.watch ?? []) c[w.event_type] = (c[w.event_type] ?? 0) + 1;
    return c;
  }, [data]);
  const watch = (data?.watch ?? []).filter((w: any) => !evFilter || w.event_type === evFilter);

  if (!date) return <State empty emptyText="No data has been imported yet. Start the hub simulator, then pick a date.">{null}</State>;
  return <State loading={loading && !data} error={error} empty={!!data && data.headline.transactions === 0 && !data.watch.length} emptyText="No transactions for this store on this date.">
    {data && <div className={`grid ${loading ? "stale" : ""}`} aria-busy={loading}>
      {data.data_quality.incomplete_files.length > 0 && <div className="banner" role="status">Data for this day is incomplete: {data.data_quality.incomplete_files.map((f: any) => f.file_name).join(", ")} was damaged or partial, so totals are understated. <a href="#reconciliation">See reconciliation</a>.</div>}
      {data.data_quality.flagged_transactions > 0 && <div className="muted">{data.data_quality.flagged_transactions} transaction(s) today carry a data flag (unknown item, device, department or account).</div>}
      <div className="grid kpis">
        <Card><div className="hero"><Stat label="Total sales (net)" value={money(data.headline.total_sales)} sub={`${data.headline.sales_count} sales today`} /></div></Card>
        <Card><Stat label="Counter" value={money(data.headline.counter_sales)} sub={`${pct(Number(data.headline.counter_sales), Number(data.headline.total_sales)).toFixed(0)}% of net sales`} /></Card>
        <Card><Stat label="Self-checkout" value={money(data.headline.self_checkout_sales)} sub={`${pct(Number(data.headline.self_checkout_sales), Number(data.headline.total_sales)).toFixed(0)}% of net sales`} /></Card>
        <Card><Stat label="Transactions" value={num(data.headline.transactions)} sub={`${data.headline.sales_count} sales, ${data.headline.refund_count} refunds`} /></Card>
        <Card><Stat label="Average basket" value={money(data.headline.average_basket)} sub="net sales / completed sales" /></Card>
        <Card><Stat label="Gift card loads" value={money(data.headline.gift_card_loads)} sub={`${data.headline.gift_card_load_count} load(s), not sales`} /></Card>
      </div>
      <div className="grid g2">
        <Card title="Sales by hour (net)" right={<div className="seg" role="group" aria-label="Chart or table">
          <button aria-pressed={view === "chart"} onClick={() => setView("chart")}>Chart</button><button aria-pressed={view === "table"} onClick={() => setView("table")}>Table</button></div>}>
          {hourly.length === 0 ? <div className="state muted">No sales recorded for this day.</div> : view === "chart" ?
            <div style={{ height: 260 }} role="img" aria-label={`Net sales by hour. Busiest hour ${hourly[peak]?.hour}, ${money(hourly[peak]?.net)}.`}>
              <ResponsiveContainer><BarChart data={hourly} margin={{ top: 20, right: 8, left: 0, bottom: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--line)" />
                <XAxis dataKey="hour" tick={{ fontSize: 12, fill: "var(--muted)" }} axisLine={{ stroke: "var(--line)" }} tickLine={false} interval="preserveStartEnd" minTickGap={16} />
                <YAxis tick={{ fontSize: 12, fill: "var(--muted)" }} axisLine={false} tickLine={false} tickFormatter={compact} width={48} />
                <Tooltip content={<HourTip />} cursor={{ fill: "var(--viz-wash)" }} />
                <Bar dataKey="net" fill="var(--viz)" radius={[4, 4, 0, 0]} maxBarSize={24} isAnimationActive={false}>
                  <LabelList dataKey="net" content={({ x, y, width, index }: any) => index === peak
                    ? <text x={Number(x) + Number(width) / 2} y={Number(y) - 6} textAnchor="middle" fontSize={12} fontWeight={600} fill="var(--ink)">{money(hourly[index].net).replace(".00", "")}</text> : null} />
                </Bar>
              </BarChart></ResponsiveContainer></div>
            : <div className="scroll tall"><table><thead><tr><th>Hour</th><th className="r">Transactions</th><th className="r">Net sales</th></tr></thead>
              <tbody>{hourly.map((h: any) => <tr key={h.hour}><td>{h.hour}</td><td className="r">{h.n}</td><td className="r">{money(h.net)}</td></tr>)}</tbody></table></div>}
        </Card>
        <Card title="Tenders"><div className="scroll"><table><thead><tr><th>Tender</th><th className="r">Count</th><th className="r">Share</th><th className="r">Amount</th></tr></thead>
          <tbody>{data.tenders.map((t: any) => <tr key={t.tender_type}><td>{t.tender_type}</td><td className="r">{t.n}</td>
            <td><div className="cell-meter"><Meter pct={pct(Number(t.amount), tenderTotal)} /><span className="share">{pct(Number(t.amount), tenderTotal).toFixed(0)}%</span></div></td>
            <td className="r">{money(t.amount)}</td></tr>)}</tbody></table></div></Card>
      </div>
      <Card title="Departments" right={<div className="seg" role="group" aria-label="Sort departments">
        <button aria-pressed={deptSort === "code"} onClick={() => setDeptSort("code")}>By department</button><button aria-pressed={deptSort === "sales"} onClick={() => setDeptSort("sales")}>By sales</button></div>}>
        <div className="scroll"><table><thead><tr><th>Dept</th><th>Name</th><th className="r">Qty</th><th className="r">Sales</th><th className="r" aria-label="Relative size"></th></tr></thead>
          <tbody>{depts.map((d: any) => <tr key={d.dept_code}><td>{d.dept_code}</td><td>{d.name} {!d.is_known && <Badge kind="warn">unknown</Badge>}</td><td className="r">{num(d.qty, 3)}</td><td className="r">{money(d.amount)}</td>
            <td><div className="cell-meter"><Meter pct={pct(Number(d.amount), deptMax)} /></div></td></tr>)}</tbody></table></div></Card>
      <Card title="Watch list (newest first)">
        <State empty={!data.watch.length} emptyText="No voids, cancellations, refunds, no-sales or cash drops on this day.">
          <div className="chips" role="group" aria-label="Filter watch list by event">
            <button className="chip" aria-pressed={!evFilter} onClick={() => setEvFilter("")}>All<b>{data.watch.length}</b></button>
            {Object.entries(evCounts).map(([k, n]) => <button key={k} className="chip" aria-pressed={evFilter === k} onClick={() => setEvFilter(evFilter === k ? "" : k)}>{evLabel[k] ?? k}<b>{n}</b></button>)}
          </div>
          <div className="scroll tall"><table><thead><tr><th>Time</th><th>Event</th><th>Register</th><th>Staff</th><th className="r">Amount</th><th>Txn</th></tr></thead>
            <tbody>{watch.map((w: any, i: number) => <tr key={i} {...rowProps(() => openTxn(store, w.seq))}>
              <td>{String(w.occurred_local).slice(11, 16)}</td><td><Badge kind={w.event_type.includes("CANCEL") || w.event_type === "VOID_LINE" ? "warn" : "muted"}>{evLabel[w.event_type] ?? w.event_type}</Badge> <span className="muted">{w.detail}</span></td>
              <td>{w.device_id}</td><td>{w.staff_name} <span className="muted">({w.staff_id})</span></td><td className="r">{Number(w.amount) ? money(w.amount) : ""}</td><td className="mono">{w.seq}</td></tr>)}</tbody></table></div>
        </State>
      </Card>
    </div>}
  </State>;
}
