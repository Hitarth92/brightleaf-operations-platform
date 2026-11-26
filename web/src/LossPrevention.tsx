import { money, useFetch, useLive } from "./api";
import { Badge, Card, State, statusKind } from "./ui";

export default function LossPrevention({ store, date, openTxn }: { store: string; date: string; openTxn: (s: string, q: number) => void }) {
  const { data, loading, error, reload, reloadLoud } = useFetch<any>(store && date ? `/api/lossprev?store=${store}&date=${date}` : null, [store, date]);
  useLive(reload);
  return <State loading={loading && !data} error={error}>{data && <div className="grid">
    <div className="row"><h2>{data.store} · {data.date}</h2><span className="muted">written by: {data.generated_by}</span>{data.fallback_reason && <Badge kind="muted">{data.fallback_reason}</Badge>}
      <span style={{ flex: 1 }} /><button className="ghost" onClick={() => fetch(`/api/lossprev?store=${store}&date=${date}&refresh=true`).then(reloadLoud)}>Regenerate</button></div>
    {data.incomplete_data.length > 0 && <div className="banner">Some data for this day is missing ({data.incomplete_data.map((x: any) => x.file).join(", ")}). Cash differences are not reported for incomplete days.</div>}
    <Card title="Summary"><p className="lead"><b>{data.headline}</b></p></Card>
    <State empty={!data.statements.length} emptyText="Nothing unusual found for this store and day.">{data.statements.map((s: any) => <Card key={s.rank}><div className="row"><Badge kind={statusKind(s.severity)}>{s.severity}</Badge><b>#{s.rank}</b><span>{s.text}</span></div>
      <div className="row mt"><span className="muted">Evidence:</span>{s.transactions.slice(0, 30).map((t: any) => <button key={t.seq} className="ghost sm" onClick={() => openTxn(t.store, t.seq)} title={t.kind}>#{t.seq}{t.time && ` ${t.time}`}</button>)}{s.transactions.length > 30 && <span className="muted">+{s.transactions.length - 30} more</span>}</div>
      <div className="muted small mt">rule: {s.rules.join(", ")}</div></Card>)}</State>
    <div className="muted">Detection is rule-based and deterministic. A model only ranks and words the findings; every number in the text is checked against the findings, and each statement links to the transactions behind it. Findings need human review: they are not proof of wrongdoing.</div>
  </div>}</State>;
}
