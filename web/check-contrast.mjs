// WCAG contrast gate: reads the colour tokens from src/styles.css and checks every text/background pair in light and dark.
// node check-contrast.mjs   (exit 1 on any failure). Text needs 4.5:1; chart marks and UI outlines need 3:1.
import { readFileSync } from "node:fs";
const css = readFileSync(new URL("./src/styles.css", import.meta.url), "utf8");
const block = (re) => Object.fromEntries([...css.match(re)[1].matchAll(/--([\w-]+):(#[0-9a-fA-F]{3,8})/g)].map(m => [m[1], m[2]]));
const light = block(/:root\{([^}]*)\}/);
const dark = { ...light, ...block(/prefers-color-scheme:dark\)\{:root\{([^}]*)\}/) };
const lum = (h) => { h = h.length === 4 ? "#" + [...h.slice(1)].map(c => c + c).join("") : h; h = h.slice(1, 7); const [r, g, b] = [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255).map(c => (c <= .03928 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4)); return .2126 * r + .7152 * g + .0722 * b; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
const TEXT = [["ink", "bg"], ["ink", "card"], ["muted", "bg"], ["muted", "card"], ["muted", "brand2"], ["ink", "brand2"], ["brand", "card"], ["brand", "bg"], ["brand", "brand2"],
  ["on-brand", "brand"], ["on-bad", "bad"], ["bad", "card"], ["warn", "card"], ["warn", "bg"], ["ok", "card"]];
const GRAPHIC = [["viz", "card"], ["viz", "bg"], ["brand", "bg"]];
let fail = 0;
for (const [name, t] of [["light", light], ["dark", dark]]) {
  for (const [list, min] of [[TEXT, 4.5], [GRAPHIC, 3]]) for (const [a, b] of list) {
    const r = ratio(t[a], t[b]); const ok = r >= min; if (!ok) fail++;
    console.log(`${ok ? "PASS" : "FAIL"}  ${name.padEnd(5)} ${r.toFixed(2).padStart(5)}  (needs ${min})  ${a} on ${b}  ${t[a]} / ${t[b]}`);
  }
}
console.log(fail ? `\n${fail} contrast failure(s)` : "\nAll contrast checks pass");
process.exit(fail ? 1 : 0);
