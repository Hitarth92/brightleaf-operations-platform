import { useEffect, useState } from "react";
import Accounts from "./Accounts";
import Dashboard from "./Dashboard";
import Imports from "./Imports";
import Invoices from "./Invoices";
import LossPrevention from "./LossPrevention";
import Prices from "./Prices";
import Reconciliation from "./Reconciliation";
import Transactions, { TxnDetail } from "./Transactions";
import { useFetch, useLive } from "./api";

const TABS = [["dashboard", "Dashboard"], ["transactions", "Transactions"], ["reconciliation", "Reconciliation"], ["prices", "Prices"], ["accounts", "Accounts"], ["invoices", "Invoices"], ["loss", "Loss prevention"], ["imports", "Imports"]] as const;

export default function App() {
  const [tab, setTab] = useState<string>(location.hash.slice(1) || "dashboard");
  const [store, setStore] = useState("BL01"); const [date, setDate] = useState("");
  const [txn, setTxn] = useState<{ store: string; seq: number } | null>(null);
  const dates = useFetch<string[]>(`/api/dates`);
  const live = useLive(() => dates.reload());
  useEffect(() => { const h = () => setTab(location.hash.slice(1) || "dashboard"); window.addEventListener("hashchange", h); return () => window.removeEventListener("hashchange", h); }, []);
  useEffect(() => { if (dates.data?.length && (!date || !dates.data.includes(date))) setDate(dates.data[Math.min(4, dates.data.length - 1)]); }, [dates.data]); // eslint-disable-line
  const go = (t: string) => { location.hash = t; setTab(t); };
  const needsDay = ["dashboard", "reconciliation", "loss"].includes(tab);
  return <>
    <a className="skip" href="#main">Skip to content</a>
    <nav aria-label="Main"><span className="brand">Brightleaf Ops</span>{TABS.map(([k, l]) => <button key={k} className={tab === k ? "on" : ""} aria-current={tab === k ? "page" : undefined} onClick={() => go(k)}>{l}</button>)}<span className="spacer" /><span className={`live ${live ? "on" : ""}`}><i />{live ? "live" : "offline"}</span></nav>
    <main id="main"><h1 className="sr">{TABS.find(([k]) => k === tab)?.[1] ?? "Brightleaf Ops"}</h1>
      {needsDay && <div className="bar"><select value={store} onChange={e => setStore(e.target.value)} aria-label="Store"><option value="BL01">BL01 Riverside</option><option value="BL02">BL02 Old Town</option></select>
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
      {tab === "loss" && <LossPrevention store={store} date={date} openTxn={(s, q) => setTxn({ store: s, seq: q })} />}
      {tab === "imports" && <Imports />}
    </main>
    {txn && <TxnDetail store={txn.store} seq={txn.seq} onClose={() => setTxn(null)} />}
  </>;
}
