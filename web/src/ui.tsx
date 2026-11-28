import React from "react";

export function State({ loading, error, empty, emptyText, children }: { loading?: boolean; error?: string | null; empty?: boolean; emptyText?: string; children: React.ReactNode }) {
  if (loading) return <div className="state"><span className="spinner" /> Loading…</div>;
  if (error) return <div className="state err" role="alert">Couldn't load this ({error}). Check that the platform is running, then reload the page.</div>;
  if (empty) return <div className="state muted">{emptyText ?? "Nothing here yet."}</div>;
  return <>{children}</>;
}
export const Card = ({ title, children, right }: { title?: string; children: React.ReactNode; right?: React.ReactNode }) => (
  <section className="card">{(title || right) && <header><h3>{title}</h3>{right}</header>}{children}</section>);
export const Badge = ({ kind, children }: { kind: string; children: React.ReactNode }) => <span className={`badge ${kind}`}>{children}</span>;
export const statusKind = (s: string) => ({ Matched: "ok", Mismatch: "bad", "Review required": "warn", APPLIED: "ok", PENDING: "warn", SENDING: "warn", REJECTED: "bad", PARTIAL: "warn", DRAFT: "muted", high: "bad", medium: "warn", low: "muted", WARN: "warn", ERROR: "bad" } as any)[s] ?? "muted";
export const Stat = ({ label, value, sub }: { label: string; value: React.ReactNode; sub?: React.ReactNode }) => (
  <div className="stat"><div className="label">{label}</div><div className="value">{value}</div>{sub && <div className="sub">{sub}</div>}</div>);
export function Modal({ onClose, title, children }: { onClose: () => void; title: string; children: React.ReactNode }) {
  return <div className="modal-bg" onClick={onClose}><div className="modal" onClick={e => e.stopPropagation()} role="dialog" aria-label={title}>
    <header><h3>{title}</h3><button onClick={onClose} aria-label="Close">✕</button></header>{children}</div></div>;
}

/** A clickable table row that also works from the keyboard: Tab to reach it, Enter or Space to open. */
export const rowProps = (open: () => void) => ({
  className: "click", tabIndex: 0, onClick: open,
  onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } },
});

/** A thin one-hue bar for a share of a whole. Decorative: the figure beside it carries the value. */
export const Meter = ({ pct }: { pct: number }) => <div className="meter" aria-hidden="true"><i style={{ width: `${Math.max(0, Math.min(100, pct))}%` }} /></div>;
