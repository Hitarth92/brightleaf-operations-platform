import { useState } from "react";
import { useFetch, useLive } from "./api";
import { Badge, Card, State, statusKind } from "./ui";

export default function Imports() {
  const imp = useFetch<any[]>("/api/imports?limit=150"); const flags = useFetch<any[]>("/api/flags/summary"); const q = useFetch<any[]>("/api/quarantine"); const [st, setSt] = useState("");
  useLive(() => { imp.reload(); flags.reload(); q.reload(); });
  const rows = imp.data?.filter(r => !st || r.status === st);
  return <div className="grid">
    <div className="grid g2">
      <Card title="Quarantined files and records"><State loading={q.loading} error={q.error} empty={!!q.data && !q.data.length} emptyText="Nothing has been quarantined."><table><thead><tr><th>File</th><th>Scope</th><th>Reason</th></tr></thead><tbody>{q.data?.map(x => <tr key={x.id}><td>{x.file_name}</td><td>{x.scope}{x.record_ref && ` (${x.record_ref})`}</td><td className="expl">{x.reason}</td></tr>)}</tbody></table></State></Card>
      <Card title="Flagged for review"><State loading={flags.loading} error={flags.error} empty={!!flags.data && !flags.data.length} emptyText="No data flags raised."><table><tbody>{flags.data?.map(f => <tr key={f.kind}><td>{f.kind}</td><td className="r">{f.n}</td></tr>)}</tbody></table></State></Card>
    </div>
    <Card title="Import history" right={<select value={st} onChange={e => setSt(e.target.value)} aria-label="Status filter"><option value="">All</option><option>LOADED</option><option>PARTIAL</option><option>DUPLICATE_FILE</option><option>QUARANTINED</option></select>}>
      <State loading={imp.loading && !imp.data} error={imp.error} empty={!!rows && !rows.length} emptyText="No imported files match this filter."><div className="scroll"><table><thead><tr><th>File</th><th>Kind</th><th>Fmt</th><th>Store / date</th><th className="r">Accepted</th><th className="r">Duplicates</th><th className="r">Flagged</th><th className="r">Rejected</th><th>Status</th></tr></thead>
        <tbody>{rows?.map(r => <tr key={r.id}><td>{r.file_name}</td><td>{r.file_kind}</td><td>{r.format_version}</td><td>{r.store_id} {r.business_date}</td><td className="r">{r.rows_accepted}</td><td className="r">{r.rows_duplicate}</td><td className="r">{r.rows_flagged}</td><td className="r">{r.rows_rejected}</td>
          <td><Badge kind={r.status === "LOADED" ? "ok" : r.status === "DUPLICATE_FILE" ? "muted" : "warn"}>{r.status}</Badge>{r.reason && <div className="expl">{r.reason}</div>}</td></tr>)}</tbody></table></div></State></Card>
  </div>;
}
