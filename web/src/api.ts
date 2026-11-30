import { useCallback, useEffect, useRef, useState } from "react";

export async function api<T = any>(path: string, opts: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = opts;
  const init: RequestInit = { ...rest };
  if (json !== undefined) { init.method = init.method ?? "POST"; init.headers = { "Content-Type": "application/json" }; init.body = JSON.stringify(json); }
  const r = await fetch(path, init);
  if (r.status === 401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event("bl-signed-out"));
  if (!r.ok) {
    let msg = r.statusText;
    try { const b = await r.json(); msg = typeof b.detail === "string" ? b.detail : JSON.stringify(b.detail ?? b); } catch { /* keep status text */ }
    throw new Error(msg);
  }
  return r.json();
}

export function useFetch<T = any>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(!!path);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);
  const load = useCallback((quiet = false) => {
    if (!path) { setData(null); setLoading(false); return; }
    const mine = ++seq.current;
    if (!quiet) setLoading(true);
    api<T>(path).then(d => { if (mine === seq.current) { setData(d); setError(null); } })
      .catch(e => { if (mine === seq.current) setError(String(e.message ?? e)); })
      .finally(() => { if (mine === seq.current) setLoading(false); });
  }, [path]);
  useEffect(() => { load(); }, [load, ...deps]); // eslint-disable-line react-hooks/exhaustive-deps
  return { data, loading, error, reload: () => load(true), reloadLoud: () => load(false) };
}

/** Server-sent events: calls cb whenever the platform imports a new file. Falls back to polling if SSE drops. */
export function useLive(cb: () => void) {
  const ref = useRef(cb); ref.current = cb;
  const [live, setLive] = useState(false);
  useEffect(() => {
    let es: EventSource | null = null; let timer: number | undefined; let first = true;
    const poll = () => { timer = window.setInterval(() => ref.current(), 5000); };
    try {
      es = new EventSource("/api/stream");
      es.onmessage = () => { setLive(true); if (first) { first = false; return; } ref.current(); };
      es.onerror = () => { setLive(false); if (!timer) poll(); };
    } catch { poll(); }
    return () => { es?.close(); if (timer) clearInterval(timer); };
  }, []);
  return live;
}

export const money = (v: any) => (v === null || v === undefined || v === "" ? "–" : Number(v).toLocaleString("en-US", { style: "currency", currency: "USD" }));
export const num = (v: any, d = 0) => (v === null || v === undefined ? "–" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d }));
