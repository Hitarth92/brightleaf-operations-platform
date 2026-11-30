import { useEffect, useState } from "react";
import { api, money, useFetch } from "./api";
import { Badge, Card, State, rowProps, statusKind } from "./ui";

function NewItems({ id, target, busy, run }: { id: number; target: string; busy: boolean; run: (f: () => Promise<any>, ok?: string) => Promise<any> }) {
  const [sug, setSug] = useState<any[] | null>(null); const [pick, setPick] = useState<Record<number, boolean>>({});
  const load = () => run(async () => { const s = await api<any[]>(`/api/invoices/${id}/new-items?target=${target}`); setSug(s); setPick(Object.fromEntries(s.map(x => [x.line, x.can_add]))); });
  const edit = (line: number, k: string, v: string) => setSug(sug!.map(x => x.line === line ? { ...x, [k]: v } : x));
  const chosen = (sug ?? []).filter(x => pick[x.line]);
  const bad = chosen.filter(x => x.description.length > 24 || !x.item_code || !x.dept_code || !x.tax_group || !/^\d+\.\d{2}$/.test(String(x.price)));
  return <Card title="New items: suggestions for review"><div className="row"><button disabled={busy} onClick={load}>Suggest details for new items</button>
    <span className="muted">Department and tax group come from the most similar items on your price list; check them before adding.</span></div>
    {sug && sug.length === 0 && <div className="muted mt">Every line matched an item on the price list.</div>}
    {sug && sug.length > 0 && <><div className="scroll"><table><thead><tr><th></th><th>Invoice line</th><th>Code</th><th>Description (max 24)</th><th>Dept</th><th>Tax</th><th className="r">Price</th><th>Based on</th></tr></thead>
      <tbody>{sug.map(x => <tr key={x.line}><td><input type="checkbox" aria-label={`Add ${x.invoice_description}`} checked={!!pick[x.line]} disabled={!x.item_code} onChange={e => setPick({ ...pick, [x.line]: e.target.checked })} /></td>
        <td>{x.invoice_description}{x.missing.length > 0 && <div className="expl">missing: {x.missing.join(", ")}</div>}</td>
        <td><input className="mono" style={{ width: 120 }} value={x.item_code ?? ""} onChange={e => edit(x.line, "item_code", e.target.value)} /></td>
        <td><input style={{ width: 190 }} value={x.description} maxLength={40} onChange={e => edit(x.line, "description", e.target.value)} />{x.description.length > 24 && <div className="expl">{x.description.length} characters: the hub allows 24</div>}</td>
        <td><input style={{ width: 48 }} value={x.dept_code ?? ""} onChange={e => edit(x.line, "dept_code", e.target.value)} /></td><td><input style={{ width: 48 }} value={x.tax_group ?? ""} onChange={e => edit(x.line, "tax_group", e.target.value)} /></td>
        <td className="r"><input style={{ width: 70, textAlign: "right" }} value={x.price ?? ""} onChange={e => edit(x.line, "price", e.target.value)} /></td>
        <td className="muted">{x.basis.slice(0, 2).join("; ") || "no similar item found"}</td></tr>)}</tbody></table></div>
      <div className="row mt"><button disabled={busy || chosen.length === 0 || bad.length > 0} onClick={() => run(async () => { await api(`/api/invoices/${id}/new-item-drafts`, { json: { items: chosen.map(x => ({ item_code: x.item_code, variant: x.variant, description: x.description, dept_code: x.dept_code, tax_group: x.tax_group, price: x.price, unit: x.unit, containers: x.containers, min_age: x.min_age })) } }); }, "Draft created: open the Prices page to review it and send it to the hub.")}>Create 'add item' draft ({chosen.length})</button>
        {bad.length > 0 && <span className="muted">{bad.length} selected row(s) are incomplete.</span>}</div></>}</Card>;
}

function Review({ id, onBack }: { id: number; onBack: () => void }) {
  const { data, loading, error, reload } = useFetch<any>(`/api/invoices/${id}`, [id]);
  const [ex, setEx] = useState<any>(null); const [store, setStore] = useState<string>("");
  const [target, setTarget] = useState("0.35"); const [mar, setMar] = useState<any[] | null>(null); const [msg, setMsg] = useState<{ k: string; t: string } | null>(null); const [busy, setBusy] = useState(false);
  useEffect(() => { if (data) { setEx(structuredClone(data.extraction)); setStore(data.store_id ?? ""); } }, [data]);
  if (loading || !data || !ex) return <State loading={loading} error={error}>{null}</State>;
  const saved = data.status === "SAVED";
  const setLine = (i: number, k: string, v: any) => { const n = structuredClone(ex); n.lines[i][k] = v; setEx(n); };
  const run = async (f: () => Promise<any>, ok?: string) => { setBusy(true); setMsg(null); try { const r = await f(); if (ok) setMsg({ k: "ok", t: ok }); return r; } catch (e: any) { setMsg({ k: "bad", t: e.message }); } finally { setBusy(false); } };
  const recheck = () => run(async () => { await api(`/api/invoices/${id}`, { method: "PUT", json: { store: store || null, extraction: ex } }); reload(); setMar(null); }, "Re-checked.");
  const issues: any[] = data.issues; const errors = issues.filter(i => i.severity === "ERROR");
  const lineIssues = (i: number) => issues.filter(x => x.where === `line ${i + 1}`);
  const addLine = () => setEx({ ...ex, lines: [...ex.lines, { item_code: null, description: "", cases: "1", units_per_case: "1", pack_raw: null, case_cost: "0.00", line_total: "0.00" }] });
  return <div className="grid">
    <div className="row"><button className="ghost" onClick={onBack}>← All invoices</button><h2>{data.file_name}</h2><Badge kind={statusKind(data.status === "SAVED" ? "APPLIED" : data.status === "NEEDS_MANUAL" ? "WARN" : "DRAFT")}>{data.status}</Badge><span className="muted">extracted by: {data.provider}</span></div>
    {data.error && <div className="banner">{data.error}. Enter the invoice by hand below; the same checks and matching still apply.</div>}
    {msg && <div className={`banner ${msg.k}`} role="status">{msg.t}</div>}
    <div className="split">
      <Card title="Original">{data.mime === "application/pdf" ? <iframe title="invoice" src={`/api/invoices/${id}/file`} style={{ width: "100%", height: 560, border: 0 }} /> : <img className="doc" alt="invoice" src={`/api/invoices/${id}/file`} />}</Card>
      <div className="grid">
        <Card title="Header"><div className="bar">
          <label>Supplier <input value={ex.supplier} disabled={saved} onChange={e => setEx({ ...ex, supplier: e.target.value })} /></label>
          <label>Invoice no. <input value={ex.invoice_no} disabled={saved} onChange={e => setEx({ ...ex, invoice_no: e.target.value })} style={{ width: 120 }} /></label>
          <label>Date <input type="date" value={ex.date} disabled={saved} onChange={e => setEx({ ...ex, date: e.target.value })} /></label>
          <label>Store <select value={store} disabled={saved} onChange={e => setStore(e.target.value)}><option value="">choose…</option><option>BL01</option><option>BL02</option></select></label>
          <label>Printed total <input value={ex.printed_total} disabled={saved} onChange={e => setEx({ ...ex, printed_total: e.target.value })} style={{ width: 100 }} /></label></div>
          <div className="muted">Lines add up to {money(data.totals?.lines_sum)} · fees {money(data.totals?.fees)} · discounts {money(data.totals?.discounts)} · computed total {money(data.totals?.computed_total)}</div>
          {ex.fees.concat(ex.discounts).map((f: any, i: number) => <div key={i} className="muted">{f.name}: {money(f.amount)}</div>)}</Card>
        <Card title="Checks (done in code, not by the model)">{issues.length === 0 ? <Badge kind="ok">All checks pass</Badge> : issues.map((i, k) => <div key={k} className="mb"><Badge kind={statusKind(i.severity)}>{i.severity}</Badge> <span className="muted">{i.where}</span> {i.message}</div>)}</Card>
      </div>
    </div>
    <Card title="Lines and price list match" right={!saved && <button className="ghost" onClick={addLine}>+ line</button>}>
      <div className="scroll"><table><thead><tr><th>#</th><th>Code</th><th>Description</th><th className="r">Cases</th><th className="r">Units/case</th><th className="r">Case cost</th><th className="r">Line total</th><th className="r">Unit cost</th><th>Match to price list</th><th className="r">Price</th><th className="r">Margin</th></tr></thead>
        <tbody>{ex.lines.map((l: any, i: number) => { const m = data.matches[i]; return <tr key={i} style={lineIssues(i).some(x => x.severity === "ERROR") ? { background: "color-mix(in srgb, var(--bad) 10%, transparent)" } : {}}>
          <td>{i + 1}</td>
          <td><input style={{ width: 120 }} className="mono" disabled={saved} value={l.item_code ?? ""} onChange={e => setLine(i, "item_code", e.target.value || null)} /></td>
          <td><input style={{ width: 190 }} disabled={saved} value={l.description} onChange={e => setLine(i, "description", e.target.value)} />{l.handwritten_note && <div className="expl">handwritten: {l.handwritten_note}</div>}</td>
          {["cases", "units_per_case", "case_cost", "line_total"].map(k => <td key={k} className="r"><input style={{ width: 74, textAlign: "right" }} disabled={saved} value={l[k] ?? ""} onChange={e => setLine(i, k, e.target.value)} /></td>)}
          <td className="r">{m?.unit_cost ?? "–"}</td>
          <td>{m && <><Badge kind={m.status === "exact" || m.status === "fuzzy" || m.status === "manual" ? "ok" : m.status === "uncertain" ? "warn" : "muted"}>{m.status}{m.status !== "new" && m.status !== "manual" && ` ${Math.round(m.confidence * 100)}%`}</Badge>{" "}
            {m.description ?? <span className="muted">{m.reason}</span>}
            {!saved && <div><select value={l.match_choice ? (l.match_choice.new ? "__new" : `${l.match_choice.code}|${l.match_choice.variant}`) : ""} onChange={e => { const v = e.target.value; setLine(i, "match_choice", v === "" ? undefined : v === "__new" ? { new: true } : { code: v.split("|")[0], variant: v.split("|")[1] }); }} aria-label="Override match">
              <option value="">{m.manual ? "automatic" : "automatic match"}</option>{m.candidates.map((c: any) => <option key={c.code + c.variant} value={`${c.code}|${c.variant}`}>{c.description} ({Math.round(c.score * 100)}%)</option>)}<option value="__new">mark as new item</option></select></div>}</>}</td>
          <td className="r">{m?.current_price ? money(m.current_price) : "–"}</td><td className="r">{m?.margin_pct ? `${m.margin_pct}%` : "–"}</td></tr>; })}</tbody></table></div>
      {!saved && <div className="row mt"><button className="ghost" disabled={busy} onClick={recheck}>Re-check my edits</button>
        <button disabled={busy || errors.length > 0} onClick={() => run(async () => { await api(`/api/invoices/${id}/save`, { method: "POST" }); reload(); }, "Saved as a purchase.")}>Save as purchase</button>
        {errors.length > 0 && <button className="danger" disabled={busy} onClick={() => confirm(`${errors.length} check(s) still fail. Save anyway? The override is recorded.`) && run(async () => { await api(`/api/invoices/${id}/save?override=true`, { method: "POST" }); reload(); }, "Saved with the override recorded.")}>Save anyway (override)</button>}
        {errors.length > 0 && <span className="muted">{errors.length} check(s) must be fixed or overridden.</span>}</div>}
    </Card>
    {data.store_id && ex.lines.length > 0 && <Card title="Margin and price suggestions"><div className="row"><label>Target margin <input style={{ width: 70 }} value={target} onChange={e => setTarget(e.target.value)} /> (0.35 = 35%)</label>
      <button disabled={busy} onClick={() => run(async () => setMar(await api(`/api/invoices/${id}/margins?target=${target}`)))}>Show margins</button></div>
      {mar && <><div className="scroll"><table><thead><tr><th>Item</th><th className="r">Unit cost</th><th className="r">Price now</th><th className="r">Margin now</th><th className="r">Suggested price</th><th className="r">Margin then</th></tr></thead>
        <tbody>{mar.map(r => <tr key={r.line}><td>{r.description}</td><td className="r">{r.unit_cost}</td><td className="r">{money(r.current_price)}</td><td className="r">{r.margin_pct}%</td><td className="r">{r.needs_change ? <b>{money(r.suggested_price)}</b> : <span className="muted">no change needed</span>}</td><td className="r">{r.needs_change ? `${r.suggested_margin_pct}%` : ""}</td></tr>)}</tbody></table></div>
        <div className="row mt"><button disabled={busy || !mar.some(r => r.needs_change)} onClick={() => run(async () => { await api(`/api/invoices/${id}/price-drafts`, { json: { target } }); }, "Draft price change created: open the Prices page to review and send it to the hub.")}>Create price change draft</button></div></>}</Card>}
    {data.store_id && ex.lines.length > 0 && <NewItems id={id} target={target} busy={busy} run={run} />}
  </div>;
}

export default function Invoices() {
  const list = useFetch<any[]>("/api/invoices"); const samples = useFetch<string[]>("/api/invoices/samples");
  const [sel, setSel] = useState<number | null>(null); const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const upload = async (file: File) => { setBusy(true); setErr(null); const fd = new FormData(); fd.append("file", file); try { const r = await fetch("/api/invoices/upload", { method: "POST", body: fd }); const j = await r.json(); if (!r.ok) throw new Error(j.detail); list.reload(); setSel(j.id); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const sample = async (n: string) => { setBusy(true); setErr(null); try { const j = await api<any>(`/api/invoices/from-sample?name=${encodeURIComponent(n)}`, { method: "POST" }); list.reload(); setSel(j.id); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  if (sel !== null) return <Review id={sel} onBack={() => { setSel(null); list.reload(); }} />;
  return <div className="grid">
    <Card title="Capture a supplier invoice"><div className="row"><input type="file" accept=".pdf,.jpg,.jpeg,.png" disabled={busy} onChange={e => e.target.files?.[0] && upload(e.target.files[0])} aria-label="Upload invoice" />
      <span className="muted">or use one from the package:</span><select disabled={busy} defaultValue="" onChange={e => e.target.value && sample(e.target.value)} aria-label="Sample invoice"><option value="">choose a sample…</option>{samples.data?.map(s => <option key={s}>{s}</option>)}</select>{busy && <span className="spinner" />}</div>
      {err && <div className="banner bad" role="alert">{err}</div>}</Card>
    <Card title="Invoices"><State loading={list.loading} error={list.error} empty={!!list.data && !list.data.length} emptyText="No invoices yet. Upload one or choose a sample above."><div className="scroll"><table><thead><tr><th>File</th><th>Supplier</th><th>No.</th><th>Store</th><th className="r">Total</th><th>Status</th><th>Checks</th></tr></thead>
      <tbody>{list.data?.map(d => <tr key={d.id} {...rowProps(() => setSel(d.id))}><td>{d.file_name}</td><td>{d.supplier}</td><td>{d.invoice_no}</td><td>{d.store_id}</td><td className="r">{money(d.printed_total)}</td><td><Badge kind={statusKind(d.status === "SAVED" ? "APPLIED" : d.status === "NEEDS_MANUAL" ? "WARN" : "DRAFT")}>{d.status}</Badge></td><td>{d.errors > 0 ? <Badge kind="bad">{d.errors} to review</Badge> : <Badge kind="ok">pass</Badge>}</td></tr>)}</tbody></table></div></State></Card>
  </div>;
}
