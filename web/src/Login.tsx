import { FormEvent, useState } from "react";
import { api } from "./api";

export default function Login({ onDone }: { onDone: (u: any) => void }) {
  const [username, setUsername] = useState(""); const [password, setPassword] = useState("");
  const [err, setErr] = useState<string | null>(null); const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault(); setBusy(true); setErr(null);
    try { onDone(await api("/api/auth/login", { json: { username, password } })); }
    catch (x: any) { setErr(x.message); } finally { setBusy(false); }
  };
  return <main className="login"><form className="card" onSubmit={submit} aria-label="Sign in">
    <h1>Brightleaf Ops</h1><p className="muted">Sign in to see your store.</p>
    <label>Username <input autoFocus autoComplete="username" value={username} onChange={e => setUsername(e.target.value)} required /></label>
    <label>Password <input type="password" autoComplete="current-password" value={password} onChange={e => setPassword(e.target.value)} required /></label>
    {err && <div className="banner bad" role="alert">{err}</div>}
    <button disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
  </form></main>;
}
