import { useState } from "react";
import { api } from "./api";
import { Badge, Card } from "./ui";

const EXAMPLES = ["How did bakery sales do this week compared with last week?", "Which staff member had the most voids in October?",
  "What were the best-selling items at Riverside last week?", "How much was paid by each payment type in October?", "Sales per day at Old Town"];

export default function Ask() {
  const [q, setQ] = useState(""); const [busy, setBusy] = useState(false); const [res, setRes] = useState<any>(null); const [err, setErr] = useState<string | null>(null);
  const run = async (question: string) => {
    setQ(question); setBusy(true); setErr(null);
    try { setRes(await api("/api/ask", { json: { question } })); } catch (e: any) { setErr(e.message); setRes(null); } finally { setBusy(false); }
  };
  return <div className="grid">
    <Card title="Ask your stores">
      <form className="row" onSubmit={e => { e.preventDefault(); if (q.trim()) run(q); }}>
        <input style={{ flex: 1, minWidth: 260 }} value={q} onChange={e => setQ(e.target.value)} placeholder="e.g. Which staff member had the most voids in October?" aria-label="Your question" maxLength={500} />
        <button disabled={busy || !q.trim()}>{busy ? "Asking…" : "Ask"}</button></form>
      <div className="row mt">{EXAMPLES.map(x => <button key={x} className="ghost sm" disabled={busy} onClick={() => run(x)}>{x}</button>)}</div>
      <p className="muted">The answer is written from the result of a fixed, checked query, never from the model's memory. The query and the rows are shown below every answer. "This week" means the 7 days up to the last business date in the data.</p>
    </Card>
    {err && <div className="banner bad" role="alert">{err}</div>}
    {res && !res.answered && <Card title="I can't answer that"><p role="status">{res.answer}</p><div className="muted">Things you can ask about:</div><ul>{res.supported?.map((s: string) => <li key={s}>{s}</li>)}</ul></Card>}
    {res?.answered && <>
      <Card title="Answer" right={<Badge kind="muted">planned by {res.planner}</Badge>}><p role="status" style={{ fontSize: "1.1rem", margin: 0 }}>{res.answer}</p>
        {res.fallback_note && <p className="muted">{res.fallback_note}</p>}</Card>
      <Card title="Result table"><div className="scroll"><table><thead><tr>{res.columns.map((c: string) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>{res.rows.map((r: any, i: number) => <tr key={i}>{res.columns.map((c: string) => <td key={c} className={/amount|sales|value|qty|events|payments|transactions/.test(c) ? "r" : ""}>{String(r[c] ?? "")}</td>)}</tr>)}</tbody></table></div></Card>
      <Card title="Query used"><div className="muted">Tool <b className="mono">{res.tool}</b> with checked parameters:</div><pre className="mono" style={{ whiteSpace: "pre-wrap" }}>{JSON.stringify(res.params, null, 1)}</pre>
        <details><summary>SQL (fixed text; values are passed separately)</summary><pre className="mono" style={{ whiteSpace: "pre-wrap" }}>{res.query.sql}</pre><pre className="mono">{JSON.stringify(res.query.params)}</pre></details></Card></>}
  </div>;
}
