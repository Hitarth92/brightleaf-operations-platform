// Records the 7 required demo points as a captioned screen recording.
//   node demo-video.mjs          -> ../docs/demo/brightleaf_demo.mp4  (needs the system ffmpeg; frames come from Chrome's screencast)
// It starts its OWN stack (database schema `demo_video`, hub folders under runtime/demo, platform on :8130, simulator control port 8768),
// so it never touches the live database or hub folders. Requires the web app to be built (npm run build) and Google Chrome.
import { chromium } from "@playwright/test";
import { spawn, spawnSync } from "node:child_process";
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "..");
const PY = `${ROOT}/.venv/bin/python`, RUN = `${ROOT}/runtime/demo`, OUT = `${ROOT}/docs/demo`, PORT = 8130, BASE = `http://127.0.0.1:${PORT}`;
const DB = readFileSync(`${ROOT}/.env`, "utf8").match(/^DATABASE_URL=(.+)$/m)[1].trim();
const sleep = (ms) => new Promise(r => setTimeout(r, ms));
rmSync(RUN, { recursive: true, force: true }); rmSync(`${OUT}/raw`, { recursive: true, force: true }); mkdirSync(`${RUN}/hub`, { recursive: true }); mkdirSync(`${OUT}/raw`, { recursive: true });
spawnSync(PY, ["-c", "import psycopg,sys;c=psycopg.connect(sys.argv[1],autocommit=True);c.execute('DROP SCHEMA IF EXISTS demo_video CASCADE');c.execute('CREATE SCHEMA demo_video')", DB]);
const env = { ...process.env, HUB_OUTBOX: `${RUN}/hub/outbox`, HUB_INBOX: `${RUN}/hub/inbox`, POLL_SECONDS: "1", HUB_SIM_PORT: "8768", AI_PROVIDER: "local",
  UPLOAD_DIR: `${RUN}/uploads`, DATABASE_URL: DB + (DB.includes("?") ? "&" : "?") + "options=-csearch_path%3Ddemo_video" };
const procs = {};
const startPlatform = () => { procs.api = spawn(PY, ["-m", "uvicorn", "app.main:app", "--port", String(PORT)], { cwd: ROOT, env, stdio: ["ignore", openLog("api"), openLog("api")] }); };
import { openSync } from "node:fs";
function openLog(n) { return openSync(`${RUN}/${n}.log`, "a"); }
const sim = (...a) => spawnSync(PY, ["simulator/hub_sim.py", ...a], { cwd: ROOT, env, encoding: "utf8" }).stdout;
const api = async (p, o) => { const r = await fetch(BASE + p, o); return r.json(); };
const waitFor = async (fn, what, ms = 90_000) => { const end = Date.now() + ms; while (Date.now() < end) { try { const v = await fn(); if (v) return v; } catch {} await sleep(700); } throw new Error("timed out: " + what); };
const log = (m) => console.log(`[${new Date().toISOString().slice(11, 19)}] ${m}`);

procs.sim = spawn(PY, ["simulator/hub_sim.py", "run", "--reset", "--source", "../data_package/outbox", "--outbox", `${RUN}/hub/outbox`, "--inbox", `${RUN}/hub/inbox`,
  "--state", `${RUN}/sim_state.json`, "--log", `${RUN}/sim.log`, "--day-seconds", "8"], { cwd: ROOT, env, stdio: ["ignore", openLog("sim"), openLog("sim")] });
startPlatform();
const cleanup = () => { for (const p of Object.values(procs)) try { p.kill("SIGKILL"); } catch {} };
process.on("exit", cleanup); process.on("SIGINT", () => { cleanup(); process.exit(1); });

const browser = await chromium.launch({ channel: "chrome" });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 }, baseURL: BASE });
await ctx.addInitScript(() => {
  const mk = () => {
    if (document.getElementById("cap") || !document.body) return;
    const d = document.createElement("div"); d.id = "cap";
    d.style.cssText = "position:fixed;left:0;right:0;bottom:0;z-index:99999;background:rgba(10,24,18,.88);color:#fff;font:600 21px/1.35 system-ui,sans-serif;padding:14px 28px;pointer-events:none;border-top:3px solid #35b27a";
    d.textContent = sessionStorage.getItem("cap") || ""; d.style.display = d.textContent ? "block" : "none"; document.body.appendChild(d);
  };
  new MutationObserver(mk).observe(document, { childList: true, subtree: true }); document.addEventListener("DOMContentLoaded", mk);
});
const page = await ctx.newPage();
// Screen recording without Playwright's bundled recorder: Chrome sends a frame whenever the screen changes; each frame is shown until the next one.
const frames = []; const cdp = await ctx.newCDPSession(page);
cdp.on("Page.screencastFrame", async (f) => { frames.push({ t: f.metadata.timestamp, data: f.data }); try { await cdp.send("Page.screencastFrameAck", { sessionId: f.sessionId }); } catch {} });
await cdp.send("Page.startScreencast", { format: "jpeg", quality: 80, maxWidth: 1280, maxHeight: 720, everyNthFrame: 1 });
const cap = async (t) => { log(t); await page.evaluate((x) => { sessionStorage.setItem("cap", x); const d = document.getElementById("cap"); if (d) { d.textContent = x; d.style.display = x ? "block" : "none"; } }, t); };
const type = async (loc, text) => { await loc.click(); await loc.fill(""); await loc.pressSequentially(text, { delay: 28 }); };
const pick = async (tab, store, date) => { await page.goto(`/#${tab}`); await page.getByLabel("Store", { exact: true }).first().selectOption(store); await page.getByLabel("Business date").selectOption(date); };
const files = async () => { try { return (await api("/api/imports?limit=1000")).length; } catch { return 0; } };

await waitFor(() => api("/api/health"), "platform up");
await page.goto("/#dashboard");
await cap("Brightleaf Market operations platform. A hub simulator replays two stores' files into outbox/; the platform imports each one exactly once.");
await sleep(5000);

// ---------------------------------------------------------------- 1
await cap("1/7  The simulator is emitting files (one business day every 8 seconds). The dashboard updates by itself: no reload.");
await waitFor(async () => (await api("/api/dates")).length >= 2, "first days", 60_000);
await page.getByLabel("Store", { exact: true }).first().selectOption("BL01");
await sleep(20_000);

// ---------------------------------------------------------------- 2
await cap("2/7  The same file is re-emitted, and a damaged copy is emitted too.");
log(sim("reemit", "TLOG_BL01_000010.xml").trim()); await sleep(1500); log(sim("damage", "TLOG_BL01_000010.xml").trim());
await waitFor(async () => (await api("/api/imports?limit=1000")).some(r => r.file_name === "TLOG_BL01_000010-damaged.xml"), "damaged imported", 120_000);
await page.goto("/#imports");
await page.getByLabel("Status filter").selectOption("DUPLICATE_FILE"); await sleep(1500);
await cap("The re-emitted copy is a DUPLICATE_FILE: nothing was loaded twice. Outbox files are never moved or deleted.");
await sleep(5500);
await page.getByLabel("Status filter").selectOption("QUARANTINED"); await sleep(800);
await cap("The damaged file is QUARANTINED with the reason and the time. Its complete transactions are salvaged and flagged; the rest keep importing.");
await sleep(7500);

// ---------------------------------------------------------------- 3
await cap("3/7  Stopping the platform (kill -9) while the hub keeps writing files.");
await page.goto("/#dashboard"); procs.api.kill("SIGKILL"); await sleep(11_000);
await cap("The platform is down: the live indicator is offline, but the simulator carries on.");
await sleep(3000);
startPlatform(); await waitFor(() => api("/api/health"), "platform back", 40_000);
await cap("Platform restarted. It lists the outbox and imports every file it missed, with no duplicates.");
await page.goto("/#imports"); await page.getByLabel("Status filter").selectOption(""); 
await sleep(9000);
await waitFor(async () => (await files()) >= 289, "catch-up complete", 120_000);
await cap(`Caught up: all files imported (${await files()} audit rows incl. the re-emitted and damaged ones). Transaction (store, seq) pairs are unique.`);
await sleep(6000);

// ---------------------------------------------------------------- 4
await page.goto("/#reconciliation"); await sleep(1500);
await cap("4/7  End-of-day reconciliation: totals recomputed from the transactions and compared with the hub's own summary.");
await page.locator("button", { hasText: "02 · 10-03" }).first().click(); await sleep(2500);
await page.getByRole("heading", { name: /Computed from transactions/ }).scrollIntoViewIfNeeded();
await cap("BL02 on Oct 3: net sales differ by +25.00. A gift card load is money received, not a sale, but the hub booked it as one. The transaction is linked.");
await sleep(9000);
await page.locator("button", { hasText: "01 · 10-06" }).first().click(); await sleep(1500);
await page.getByRole("heading", { name: /Computed from transactions/ }).scrollIntoViewIfNeeded();
await cap("BL01 on Oct 6: the hub counted a voided line as a sale. Voided lines are not sales.");
await sleep(7000);
await page.locator("button", { hasText: "02 · 10-09" }).first().click(); await sleep(1500);
await page.getByRole("heading", { name: /Cash by shift/ }).scrollIntoViewIfNeeded();
await cap("BL02 on Oct 9: expected cash = opening float + cash taken - cash drops. The count is 20.00 short, and no counting rule explains it.");
await sleep(8000);

// ---------------------------------------------------------------- 5
await page.goto("/#prices"); await sleep(1200);
await cap("5/7  Bulk price change: Snacks +5%, rounded up to end in 9. Old and new prices are shown before anything is sent.");
const bulk = page.locator("section.card", { hasText: "Bulk price change" });
await bulk.getByLabel("Department", { exact: true }).selectOption("20");
await bulk.getByLabel("BL02", { exact: true }).uncheck();
await type(bulk.getByLabel("Change %"), "5");
await bulk.getByRole("button", { name: "Preview" }).click(); await sleep(5500);
await bulk.getByRole("button", { name: "Create draft change(s)" }).click(); await sleep(1500);
await cap("The draft is written to inbox/ as a .tmp file and renamed when complete. The hub answers: Pending, then Applied.");
await page.getByRole("button", { name: "Send to hub" }).first().click();
await page.locator(".badge", { hasText: "APPLIED" }).first().waitFor({ timeout: 40_000 }); await sleep(3500);
const item = (await api("/api/items?store=BL01&dept=11&limit=1")).rows[0];
const bad = await api("/api/changes", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ store: "BL01", items: [{ code: item.code, variant: item.variant, new_price: "4.99", description: "This description is far too long for the hub" }] }) });
await fetch(`${BASE}/api/changes/${bad.id}/send?force=true`, { method: "POST" });
await waitFor(async () => (await api(`/api/changes/${bad.id}`)).status === "REJECTED", "hub rejects", 40_000);
await page.goto("/#prices"); await sleep(1500);
await cap("A second change breaks the hub's rule (description over 24 characters, error E315). The hub rejects it, with the reason.");
await page.locator(".badge", { hasText: "REJECTED" }).first().scrollIntoViewIfNeeded(); await sleep(6500);
await page.getByRole("button", { name: "Fix & re-send rejected items" }).first().click(); await sleep(1500);
await cap("Fix and re-send: a new change id holds only the rejected item. Shorten the description, send again.");
await page.getByRole("button", { name: "Details" }).first().click(); await sleep(1200);
const shorter = page.getByPlaceholder("shorter description").first();
await type(shorter, "Shorter description"); await page.keyboard.press("Tab"); await sleep(1500);
await page.getByRole("button", { name: "Send to hub" }).first().click();
await page.locator(".badge", { hasText: "APPLIED" }).first().waitFor({ timeout: 40_000 });
await cap("Applied. Sending the same change again is refused by the platform, and the hub would answer ALREADY_APPLIED.");
await sleep(6500);

// ---------------------------------------------------------------- 6
await page.goto("/#invoices"); await sleep(1200);
await cap("6/7  Supplier invoice capture. Cascade Beverage: extract, check in code, correct, save as a purchase, see margins.");
await page.getByLabel("Sample invoice").selectOption({ label: "CascadeBeverage_CBC-55190.pdf" });
await page.getByRole("heading", { name: "CascadeBeverage_CBC-55190.pdf" }).waitFor({ timeout: 40_000 }); await sleep(1500);
const checks = page.getByRole("heading", { name: /Checks \(done in code/ }); await checks.scrollIntoViewIfNeeded();
await cap("The model only reads text. Code checks every figure: the printed invoice total is 10.00 higher than its lines add up to.");
await sleep(8000);
const store = page.getByLabel("Store"); if (!(await store.inputValue())) await store.selectOption("BL01");
await page.getByLabel("Printed total").scrollIntoViewIfNeeded();
await cap("The reviewer corrects the printed total to 333.60 and re-checks. The check now passes.");
await type(page.getByLabel("Printed total"), "333.60"); await page.getByRole("button", { name: "Re-check my edits" }).click(); await sleep(3500);
await page.getByRole("button", { name: "Save as purchase" }).click(); await page.getByText("Saved as a purchase.").waitFor(); await sleep(2000);
await cap("Saved as a purchase. Next: margin at the current price and a suggested price for a 35% target margin.");
await page.getByRole("button", { name: "Show margins" }).click(); await page.getByRole("heading", { name: /Margin and price suggestions/ }).scrollIntoViewIfNeeded(); await sleep(6500);
await page.getByRole("button", { name: "Suggest details for new items" }).click(); await page.getByRole("heading", { name: /New items: suggestions/ }).scrollIntoViewIfNeeded();
await cap("Bonus: Ginger Beer is not on the price list. Department and tax group are proposed from similar items, for review, then sent through the price-change flow.");
await sleep(8000);

// ---------------------------------------------------------------- 7
await pick("loss", "BL01", "2026-10-11"); await sleep(1500);
await cap("7/7  Loss prevention (5C): code finds the patterns, a model may only word them, and every statement links to its transactions.");
await sleep(7000);
await page.locator("button.ghost.sm").first().click(); await sleep(5500);
await page.keyboard.press("Escape"); await page.getByRole("button", { name: "Close" }).click().catch(() => {});
await page.goto("/#ask"); await sleep(1200);
await cap("Ask your stores (5B): the model only picks one of six checked query tools. The answer is written from the query result, and the query is shown.");
await type(page.getByLabel("Your question"), "Which staff member had the most voids in October?");
await page.locator("#main").getByRole("button", { name: "Ask", exact: true }).click(); await page.getByRole("heading", { name: "Query used" }).waitFor(); await sleep(8500);
await page.getByLabel("Your question").fill("How did bakery sales do this week compared with last week?");
await page.locator("#main").getByRole("button", { name: "Ask", exact: true }).click(); await sleep(7500);
await page.goto("/#margins"); await sleep(1000);
await cap("Monthly gross margin by department, from invoice costs. Coverage shows how much of each department has a cost: nothing is guessed.");
await sleep(7500);
await cap("Also built: login with roles and per-store access, CSV export, Docker Compose, and 100+ automated tests. Thank you.");
await sleep(5000);

await cdp.send("Page.stopScreencast"); await ctx.close(); await browser.close(); cleanup();
const dir = `${OUT}/raw`; const list = [];
frames.forEach((f, i) => { writeFileSync(`${dir}/f${String(i).padStart(6, "0")}.jpg`, Buffer.from(f.data, "base64")); const d = i + 1 < frames.length ? Math.max(0.04, frames[i + 1].t - f.t) : 1.5; list.push(`file 'f${String(i).padStart(6, "0")}.jpg'`, `duration ${d.toFixed(3)}`); });
list.push(`file 'f${String(frames.length - 1).padStart(6, "0")}.jpg'`);          // the concat demuxer needs the last file repeated
writeFileSync(`${dir}/list.txt`, list.join("\n"));
// the first encoder this ffmpeg build has: H.264 (libx264, or OpenH264 as in some distro builds) plays everywhere
let ff = { status: 1, stderr: "" };
for (const enc of [["libx264", "-crf", "27", "-preset", "fast"], ["libopenh264", "-b:v", "1800k"], ["h264_vaapi"], ["mpeg4", "-q:v", "5"]]) {
  ff = spawnSync("ffmpeg", ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", `${dir}/list.txt`, "-vf", "fps=15,scale=1280:720,format=yuv420p", "-c:v", ...enc, "-movflags", "+faststart", `${OUT}/brightleaf_demo.mp4`], { encoding: "utf8" });
  if (ff.status === 0) break;
}
if (ff.status === 0) rmSync(dir, { recursive: true, force: true });       // keep the frames if every encoder failed
log(ff.status === 0 ? `wrote docs/demo/brightleaf_demo.mp4 from ${frames.length} frames` : `ffmpeg failed (frames kept in ${dir}): ` + ff.stderr);
