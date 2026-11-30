import { useEffect, useState } from "react";
import Accounts from "./Accounts";
import Ask from "./Ask";
import Login from "./Login";
import Margins from "./Margins";
import Dashboard from "./Dashboard";
import Imports from "./Imports";
import Invoices from "./Invoices";
import LossPrevention from "./LossPrevention";
import Prices from "./Prices";
import Reconciliation from "./Reconciliation";
import Transactions, { TxnDetail } from "./Transactions";
import { api, useFetch, useLive } from "./api";

// minimum role per tab: staff < manager < owner (the server enforces the same rules; hiding a tab is only a convenience)
const TABS = [["dashboard", "Dashboard", "staff"], ["transactions", "Transactions", "staff"], ["reconciliation", "Reconciliation", "staff"], ["prices", "Prices", "staff"], ["accounts", "Accounts", "owner"],
  ["invoices", "Invoices", "manager"], ["margins", "Margins", "manager"], ["loss", "Loss prevention", "staff"], ["ask", "Ask", "staff"], ["imports", "Imports", "manager"]] as const;
const RANK: Record<string, number> = { staff: 1, manager: 2, owner: 3 };

export default function App() {
  const me = useFetch<any>("/api/auth/me");
  const [user, setUser] = useState<any>(undefined);
  useEffect(() => { if (me.data) setUser(me.data.auth_enabled ? me.data.user : me.data.user); }, [me.data]);
  useEffect(() => { const h = () => setUser(null); window.addEventListener("bl-signed-out", h); return () => window.removeEventListener("bl-signed-out", h); }, []);
  if (me.loading || (me.data && user === undefined)) return <div className="state"><span className="spinner" /> Loading…</div>;
  if (me.error) return <div className="state err" role="alert">Couldn't reach the platform ({me.error}). Check that it is running, then reload the page.</div>;
  if (!user) return <Login onDone={setUser} />;
  return <Shell user={user} authEnabled={!!me.data?.auth_enabled} signOut={async () => { await api("/api/auth/logout", { method: "POST" }).catch(() => {}); setUser(null); }} />;
}

function Shell({ user, authEnabled, signOut }: { user: any; authEnabled: boolean; signOut: () => void }) {
  const allStores = [["BL01", "BL01 Riverside"], ["BL02", "BL02 Old Town"]];
  const myStores = allStores.filter(([id]) => user.stores.includes("*") || user.stores.includes(id));
  const tabs = TABS.filter(([, , min]) => RANK[user.role] >= RANK[min]);
  const [tab, setTab] = useState<string>(location.hash.slice(1) || "dashboard");
  const [store, setStore] = useState(myStores[0]?.[0] ?? "BL01"); const [date, setDate] = useState("");
  const [txn, setTxn] = useState<{ store: string; seq: number } | null>(null);
  const dates = useFetch<string[]>(`/api/dates`);
  const live = useLive(() => dates.reload());
  useEffect(() => { const h = () => setTab(location.hash.slice(1) || "dashboard"); window.addEventListener("hashchange", h); return () => window.removeEventListener("hashchange", h); }, []);
  useEffect(() => { if (dates.data?.length && (!date || !dates.data.includes(date))) setDate(dates.data[Math.min(4, dates.data.length - 1)]); }, [dates.data]); // eslint-disable-line
  const go = (t: string) => { location.hash = t; setTab(t); };
  const needsDay = ["dashboard", "reconciliation", "loss"].includes(tab);
  return <>
    <a className="skip" href="#main">Skip to content</a>
    <nav aria-label="Main"><span className="brand">Brightleaf Ops</span>{tabs.map(([k, l]) => <button key={k} className={tab === k ? "on" : ""} aria-current={tab === k ? "page" : undefined} onClick={() => go(k)}>{l}</button>)}<span className="spacer" />{authEnabled && <span className="muted" style={{ marginRight: 8 }}>{user.name} ({user.role}) <button className="ghost sm" onClick={signOut}>Sign out</button></span>}<span className={`live ${live ? "on" : ""}`}><i />{live ? "live" : "offline"}</span></nav>
    <main id="main"><h1 className="sr">{tabs.find(([k]) => k === tab)?.[1] ?? "Brightleaf Ops"}</h1>
      {needsDay && <div className="bar"><select value={store} onChange={e => setStore(e.target.value)} aria-label="Store">{myStores.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select>
        <span className="stepper"><button className="ghost" aria-label="Previous day" disabled={!dates.data || dates.data.indexOf(date) <= 0} onClick={() => dates.data && setDate(dates.data[dates.data.indexOf(date) - 1])}>‹</button>
          <select value={date} onChange={e => setDate(e.target.value)} aria-label="Business date">{dates.data?.map(d => <option key={d}>{d}</option>)}</select>
          <button className="ghost" aria-label="Next day" disabled={!dates.data || dates.data.indexOf(date) >= dates.data.length - 1} onClick={() => dates.data && setDate(dates.data[dates.data.indexOf(date) + 1])}>›</button></span>
        {dates.data && dates.data.length === 0 && <span className="muted">No data yet. Start the hub simulator.</span>}</div>}
      {tab === "dashboard" && <Dashboard store={store} date={date} openTxn={(s, q) => setTxn({ store: s, seq: q })} />}
      {tab === "transactions" && <Transactions />}
      {tab === "reconciliation" && <Reconciliation store={store} date={date} setStore={setStore} setDate={setDate} openTxn={(s, q) => setTxn({ store: s, seq: q })} />}
      {tab === "prices" && <Prices />}
      {tab === "accounts" && <Accounts />}
      {tab === "invoices" && <Invoices />}
      {tab === "margins" && <Margins stores={myStores.map(([id]) => id)} />}
      {tab === "ask" && <Ask />}
      {tab === "loss" && <LossPrevention store={store} date={date} openTxn={(s, q) => setTxn({ store: s, seq: q })} />}
      {tab === "imports" && <Imports />}
    </main>
    {txn && <TxnDetail store={txn.store} seq={txn.seq} onClose={() => setTxn(null)} />}
  </>;
}
