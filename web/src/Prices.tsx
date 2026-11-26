import { useState } from "react";
import { api, money, useFetch, useLive } from "./api";
import { Badge, Card, Modal, State, statusKind } from "./ui";

function ChangeCard({ c, reload }: { c: any; reload: () => void }) {
  const [busy, setBusy] = useState(false); const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const { data, reload: rl } = useFetch<any>(open ? `/api/changes/${c.id}` : null, [c.status]);
  const act = async (f: () => Promise<any>) => { setBusy(true); setErr(null); try { await f(); reload(); rl(); } catch (e: any) { setErr(e.message); } finally { setBusy(false); } };
  const patch = (item: any, body: any) => act(() => api(`/api/changes/${c.id}/items/${item.id}`, { method: "PATCH", json: body }));
  return <div className="change">
    <div className="row"><b>{c.change_id}</b><span>{c.store_id}</span><Badge kind={statusKind(c.status)}>{c.status}</Badge><span className="muted">{c.item_count} item(s){c.rejected_count ? `, ${c.rejected_count} rejected` : ""}</span><span className="muted">{c.note}</span>
      <span style={{ flex: 1 }} /><button className="ghost" onClick={() => setOpen(!open)}>{open ? "Hide" : "Details"}</button>
      {c.status === "DRAFT" && <button disabled={busy} onClick={() => act(() => api(`/api/changes/${c.id}/send`, { method: "POST" }))}>Send to hub</button>}
      {(c.status === "REJECTED" || c.status === "PARTIAL") && <button disabled={busy} onClick={() => act(() => api(`/api/changes/${c.id}/resend-rejected`, { method: "POST" }))}>Fix & re-send rejected items</button>}</div>
    {err && <div className="banner bad" role="alert">{err}</div>}
    {c.reason && <div className="expl">Hub reason: {c.reason}</div>}
    {open && data && <div className="scroll"><table><thead><tr><th>Item</th><th>Action</th><th className="r">Old price</th><th className="r">New price</th><th>Status</th></tr></thead>
      <tbody>{data.items.map((i: any) => <tr key={i.id}><td>{i.item_description ?? i.old_description ?? i.description ?? ""} <span className="mono muted">{i.code}/{i.variant || "—"}</span></td><td>{i.action}</td><td className="r">{money(i.old_price)}</td>
        <td className="r">{data.status === "DRAFT" ? <input style={{ width: 90 }} defaultValue={i.new_price ?? ""} onBlur={e => e.target.value !== String(i.new_price ?? "") && patch(i, { new_price: e.target.value })} aria-label="New price" /> : money(i.new_price)}</td>
        <td><Badge kind={statusKind(i.status)}>{i.status}</Badge>{i.error_code && <div className="expl"><b>{i.error_code}</b> {i.message}</div>}
          {data.status === "DRAFT" && i.issues.map((x: any, k: number) => <div key={k} className="expl diff-pos"><b>{x.code}</b> {x.message}
            {x.code === "E315" && <> <input style={{ width: 170 }} placeholder="shorter description" onBlur={e => e.target.value && patch(i, { description: e.target.value })} /></>}
            {x.code === "E312" && <> <button className="ghost" onClick={() => patch(i, { variant: "000" })}>use 000</button></>}</div>)}</td></tr>)}</tbody></table>
      {data.status === "DRAFT" && !data.valid && <div className="muted">This draft has problems the hub would reject. Fix them, or send anyway to see the hub's answer: <button className="ghost" disabled={busy} onClick={() => act(() => api(`/api/changes/${c.id}/send?force=true`, { method: "POST" }))}>Send anyway</button></div>}</div>}
  </div>;
}

export default function Prices() {
  const [f, setF] = useState<any>({ store: "BL01", q: "", dept: "", tax_group: "", age: "" });
  const [page, setPage] = useState(0);
  const qs = Object.entries(f).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&");
  const items = useFetch<any>(`/api/items?${qs}&limit=50&offset=${page * 50}`, [qs, page]);
  const depts = useFetch<any[]>("/api/departments");
  const changes = useFetch<any[]>("/api/changes");
  useLive(changes.reload);
  const [edit, setEdit] = useState<any>(null); const [price, setPrice] = useState("");
  const [bulk, setBulk] = useState<any>({ stores: ["BL01"], dept: "", pct: "5", rounding: "end_in_9_up" }); const [prev, setPrev] = useState<any>(null); const [msg, setMsg] = useState<string | null>(null);
  const set = (k: string, v: string) => { setF({ ...f, [k]: v }); setPage(0); };
  const body = () => ({ ...bulk, dept: bulk.dept || null, pct: bulk.pct });
  const doPreview = async () => { setMsg(null); try { setPrev(await api("/api/changes/bulk/preview", { json: body() })); } catch (e: any) { setMsg(e.message); } };
  const doDraft = async () => { try { await api("/api/changes/bulk", { json: body() }); setPrev(null); changes.reload(); setMsg("Draft created: find it under Changes below, review it and send it."); } catch (e: any) { setMsg(e.message); } };
  const saveSingle = async () => { try { await api("/api/changes", { json: { store: edit.store_id, items: [{ code: edit.code, variant: edit.variant, new_price: price }], note: "single item edit" } }); setEdit(null); changes.reload(); } catch (e: any) { setMsg(e.message); } };
  return <div className="grid">
    <Card title="Bulk price change">
      <div className="bar">
        <label>Stores {["BL01", "BL02"].map(s => <label key={s}><input type="checkbox" checked={bulk.stores.includes(s)} onChange={e => setBulk({ ...bulk, stores: e.target.checked ? [...bulk.stores, s] : bulk.stores.filter((x: string) => x !== s) })} />{s}</label>)}</label>
        <select value={bulk.dept} onChange={e => setBulk({ ...bulk, dept: e.target.value })} aria-label="Department"><option value="">All departments</option>{depts.data?.map((d: any) => <option key={d.code} value={d.code}>{d.code} {d.name}</option>)}</select>
        <label>Change % <input style={{ width: 70 }} value={bulk.pct} onChange={e => setBulk({ ...bulk, pct: e.target.value })} /></label>
        <select value={bulk.rounding} onChange={e => setBulk({ ...bulk, rounding: e.target.value })} aria-label="Rounding"><option value="end_in_9_up">round up to end in 9</option><option value="end_in_9">nearest price ending in 9</option><option value="cent">nearest cent</option><option value="nickel">nearest 5 cents</option></select>
        <button onClick={doPreview}>Preview</button></div>
      {msg && <div className="banner" role="status">{msg}</div>}
      {prev && Object.entries(prev).map(([s, its]: any) => <div key={s}><b>{s}</b>: {its.length} item(s) change
        <div className="scroll" style={{ maxHeight: 260, overflow: "auto" }}><table><thead><tr><th>Item</th><th className="r">Old</th><th className="r">New</th></tr></thead><tbody>{its.map((i: any) => <tr key={i.code + i.variant}><td>{i.description} <span className="mono muted">{i.code}/{i.variant}</span></td><td className="r">{money(i.old_price)}</td><td className="r"><b>{money(i.new_price)}</b></td></tr>)}</tbody></table></div></div>)}
      {prev && Object.values(prev).some((x: any) => x.length) && <div className="row mt"><button onClick={doDraft}>Create draft change(s)</button><span className="muted">Nothing is sent until you press "Send to hub" on the draft.</span></div>}
    </Card>
    <Card title="Changes sent to the hub"><State loading={changes.loading && !changes.data} error={changes.error} empty={!!changes.data && !changes.data.length} emptyText="No changes yet. Preview a bulk change above to create a draft.">{changes.data?.map(c => <ChangeCard key={c.id} c={c} reload={changes.reload} />)}</State></Card>
    <Card title="Price list">
      <div className="bar"><select value={f.store} onChange={e => set("store", e.target.value)} aria-label="Store"><option>BL01</option><option>BL02</option></select>
        <input placeholder="Search description or code" value={f.q} onChange={e => set("q", e.target.value)} style={{ flex: 1 }} />
        <select value={f.dept} onChange={e => set("dept", e.target.value)} aria-label="Department filter"><option value="">All departments</option>{depts.data?.map((d: any) => <option key={d.code} value={d.code}>{d.code} {d.name}</option>)}</select>
        <select value={f.tax_group} onChange={e => set("tax_group", e.target.value)} aria-label="Tax group"><option value="">Any tax group</option>{["T0", "T1", "T2"].map(t => <option key={t}>{t}</option>)}</select>
        <select value={f.age} onChange={e => set("age", e.target.value)} aria-label="Age restriction"><option value="">Any age rule</option><option value="21">Age restricted</option></select></div>
      <State loading={items.loading && !items.data} error={items.error} empty={!!items.data && !items.data.rows.length} emptyText="No items match these filters.">{items.data && <><div className="scroll"><table><thead><tr><th>Code</th><th>Var</th><th>Description</th><th>Department</th><th className="r">Price</th><th>Tax</th><th>Age</th><th /></tr></thead>
        <tbody>{items.data.rows.map((i: any) => <tr key={i.code + i.variant + i.store_id}><td className="mono">{i.code}</td><td>{i.variant}</td><td>{i.description}</td><td>{i.dept_code} {i.dept_name}</td><td className="r">{money(i.price)}</td><td>{i.tax_group}</td><td>{i.min_age ? `${i.min_age}+` : ""}</td><td><button className="ghost sm" onClick={() => { setEdit(i); setPrice(String(i.price)); }}>Edit</button></td></tr>)}</tbody></table></div>
        <div className="row mt"><button className="ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button><span>{items.data.total} items · page {page + 1}</span><button className="ghost" disabled={(page + 1) * 50 >= items.data.total} onClick={() => setPage(page + 1)}>Next</button></div></>}</State>
    </Card>
    {edit && <Modal title={`Edit price: ${edit.description} (${edit.store_id})`} onClose={() => setEdit(null)}><div className="row"><span>Current {money(edit.price)}</span><label>New price <input value={price} onChange={e => setPrice(e.target.value)} /></label><button onClick={saveSingle}>Create draft</button></div>
      <p className="muted">This creates a draft change. Review and send it from the "Changes" list.</p></Modal>}
  </div>;
}
