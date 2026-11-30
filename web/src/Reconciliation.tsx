import { useState } from "react";
import { money, useFetch } from "./api";
import { Badge, Card, State, statusKind } from "./ui";

const sign = (d: string | null) => (d === null ? "" : Number(d) > 0 ? `+${d}` : d);

export default function Reconciliation({ store, date, setDate, setStore, openTxn }: { store: string; date: string; setDate: (d: string) => void; setStore: (s: string) => void; openTxn: (s: string, q: number) => void }) {
  const cal = useFetch<any[]>("/api/reconciliation/calendar");
  const { data, loading, error } = useFetch<any>(store && date ? `/api/reconciliation?store=${store}&date=${date}` : null, [store, date]);
  const [onlyBad, setOnlyBad] = useState(true);
  return <div className="grid">
    <Card title="All store-days"><State loading={cal.loading} error={cal.error}>
      <div className="row">{cal.data?.map(c => <button key={c.store + c.date} className={(c.store === store && c.date === date ? "" : "ghost") + " sm"} onClick={() => { setStore(c.store); setDate(c.date); }} title={`${c.store} ${c.date}: ${c.status}`}>
        {c.store.slice(2)} · {c.date.slice(5)} <Badge kind={statusKind(c.status)}>{c.status === "Review required" ? "review" : c.status.toLowerCase()}</Badge></button>)}</div></State></Card>
    <State loading={loading} error={error}>{data && <>
      <div className="row"><h2>{data.store} · {data.date}</h2><Badge kind={statusKind(data.status)}>{data.status}</Badge><span className="spacer" /><a className="btn ghost" href={`/api/export/reconciliation.csv?store=${data.store}&date=${data.date}`} download>Export CSV</a></div>
      {data.note && <div className="banner">{data.note}</div>}
      <Card title="Cash by shift: expected vs counted"><div className="scroll"><table><thead><tr><th>Shift</th><th className="r">Opening float</th><th className="r">+ Cash taken</th><th className="r">− Cash drops</th><th className="r">Expected</th><th className="r">Counted (hub)</th><th className="r">Difference</th><th>Status</th></tr></thead>
        <tbody>{data.shifts.map((s: any) => <tr key={s.shift}><td>{s.shift}</td><td className="r">{money(s.opening_float)}</td><td className="r">{money(s.cash_taken)}</td><td className="r">{money(s.cash_drops)}</td><td className="r">{money(s.expected_cash)}</td><td className="r">{money(s.counted_cash)}</td>
          <td className="r">{Number(s.difference) ? <b className="diff-neg">{sign(s.difference)}</b> : "0.00"}</td><td><Badge kind={statusKind(s.status)}>{s.status}</Badge>{s.explanation && <div className="expl">{s.explanation} {s.refs.slice(0, 6).map((q: number) => <a key={q} href="#" onClick={e => { e.preventDefault(); openTxn(data.store, q); }}> #{q}</a>)}</div>}</td></tr>)}</tbody></table></div></Card>
      <Card title="Does the hub's own summary add up?"><table><tbody>{data.checks.map((c: any) => <tr key={c.check}><td>{c.check}</td><td className="r">{money(c.left)} vs {money(c.right)}</td><td><Badge kind={c.ok ? "ok" : "bad"}>{c.ok ? "consistent" : `off by ${sign(c.diff)}`}</Badge></td></tr>)}</tbody></table></Card>
      <Card title="Computed from transactions vs hub summary" right={<label className="row"><input type="checkbox" checked={onlyBad} onChange={e => setOnlyBad(e.target.checked)} /> only differences</label>}>
        <div className="scroll"><table><thead><tr><th>Section</th><th>Line</th><th className="r">Computed</th><th className="r">Hub reported</th><th className="r">Difference</th><th>Status</th></tr></thead>
          <tbody>{data.rows.filter((r: any) => !onlyBad || r.status !== "Matched").map((r: any, i: number) => <tr key={i}><td>{r.section}</td><td>{r.key}</td><td className="r">{r.computed ?? "–"}</td><td className="r">{r.reported ?? "–"}</td><td className="r">{r.diff !== null && Number(r.diff) !== 0 ? <b className="diff-pos">{sign(r.diff)}</b> : ""}</td>
            <td><Badge kind={statusKind(r.status)}>{r.status}</Badge>{r.explanation && <div className="expl">{r.explanation} {r.refs.map((q: number) => <a key={q} href="#" onClick={e => { e.preventDefault(); openTxn(data.store, q); }}> #{q}</a>)}</div>}</td></tr>)}
            {data.rows.filter((r: any) => !onlyBad || r.status !== "Matched").length === 0 && <tr><td colSpan={6} className="muted">Every line matches the hub's summary.</td></tr>}</tbody></table></div></Card>
    </>}</State>
  </div>;
}
