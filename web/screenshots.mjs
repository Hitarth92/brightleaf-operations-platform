// Captures a screenshot of every screen against the throwaway e2e stack.  node screenshots.mjs   (E2E_AI_PROVIDER=gemini for live AI)
import { chromium } from "@playwright/test";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";

const OUT = "../docs/screenshots", BASE = "http://127.0.0.1:8120";
mkdirSync(OUT, { recursive: true });
const stack = spawn("../.venv/bin/python", ["../scripts/e2e_stack.py"], { stdio: "ignore", env: process.env });
const sleep = ms => new Promise(r => setTimeout(r, ms));
try {
  for (let n = 0, last = -1, stable = 0, t = Date.now(); stable < 3; await sleep(1000)) {
    try { n = (await (await fetch(`${BASE}/api/imports?limit=1000`)).json()).length; } catch { n = 0; }
    stable = n === last && n >= 287 ? stable + 1 : 0; last = n;
    if (Date.now() - t > 150000) throw new Error("stack did not load");
  }
  const browser = await chromium.launch({ channel: "chrome" });
  const page = await (await browser.newContext({ viewport: { width: 1280, height: 900 } })).newPage();
  let i = 0;
  const shot = async name => { await page.waitForFunction(() => !document.querySelector(".spinner")); await sleep(700); await page.screenshot({ path: `${OUT}/${String(++i).padStart(2, "0")}-${name}.png`, fullPage: true }); console.log("saved", name); };
  const day = async (tab, store, date) => { await page.goto(`${BASE}/#${tab}`); await page.getByLabel("Store", { exact: true }).first().selectOption(store); await page.getByLabel("Business date").selectOption(date); };

  await day("dashboard", "BL01", "2026-10-06"); await shot("dashboard-BL01");
  await day("dashboard", "BL02", "2026-10-03"); await shot("dashboard-BL02");
  await day("dashboard", "BL01", "2026-10-06"); await page.locator("tr.click").first().click(); await shot("transaction-detail"); await page.getByRole("button", { name: "Close" }).click();
  await page.goto(`${BASE}/#transactions`); await page.locator("tbody tr").first().waitFor(); await shot("transactions");
  await page.getByLabel("Event").selectOption("refund"); await sleep(500); await shot("transactions-filtered-refunds");
  await day("reconciliation", "BL01", "2026-10-06"); await page.locator('button[title^="BL01 2026-10-06"]').click(); await shot("reconciliation-voided-line-mismatch");
  await page.locator('button[title^="BL02 2026-10-03"]').click(); await shot("reconciliation-gift-card-as-sale");
  await page.locator('button[title^="BL01 2026-10-04"]').click(); await shot("reconciliation-hub-total-off");
  await page.locator('button[title^="BL02 2026-10-09"]').click(); await shot("reconciliation-cash-short");
  await page.goto(`${BASE}/#prices`);
  const bulk = page.locator("section.card", { hasText: "Bulk price change" });
  await bulk.getByLabel("Department", { exact: true }).selectOption("20"); await bulk.getByLabel("BL02", { exact: true }).uncheck(); await bulk.getByLabel("Change %").fill("5");
  await bulk.getByRole("button", { name: "Preview" }).click(); await bulk.locator("th", { hasText: /^New$/ }).first().waitFor(); await shot("prices-bulk-preview");
  await bulk.getByRole("button", { name: "Create draft change(s)" }).click(); await page.getByRole("button", { name: "Send to hub" }).first().waitFor(); await shot("prices-draft");
  await page.getByRole("button", { name: "Send to hub" }).first().click(); await page.locator(".badge", { hasText: "APPLIED" }).first().waitFor({ timeout: 30000 }); await shot("prices-applied-by-hub");
  // a rejected change, shown in the UI
  const item = (await (await fetch(`${BASE}/api/items?store=BL01&dept=11&limit=1`)).json()).rows[0];
  const post = (p, b, m = "POST") => fetch(BASE + p, { method: m, headers: { "content-type": "application/json" }, body: b ? JSON.stringify(b) : undefined }).then(r => r.json());
  const bad = await post("/api/changes", { store: "BL01", items: [{ code: item.code, variant: item.variant, new_price: "4.99", description: "This description is far too long for the hub" }] });
  await post(`/api/changes/${bad.id}/send?force=true`);
  for (let k = 0; k < 30; k++) { if ((await (await fetch(`${BASE}/api/changes/${bad.id}`)).json()).status === "REJECTED") break; await sleep(1000); }
  await page.reload(); await page.locator(".badge", { hasText: "REJECTED" }).first().waitFor(); await shot("prices-rejected-change");
  const fix = await post(`/api/changes/${bad.id}/resend-rejected`);
  await page.reload(); await page.getByRole("button", { name: "Send to hub" }).first().waitFor(); await shot("prices-fix-draft");
  await page.getByPlaceholder("Search description or code").fill("chips"); await sleep(800); await shot("prices-list-search");
  await page.goto(`${BASE}/#accounts`); await page.locator("tr.click").first().click(); await shot("accounts-charges-statement");
  await page.goto(`${BASE}/#invoices`); await shot("invoices-capture");
  for (const f of ["HarborCoffee_HCR-24117.pdf", "CascadeBeverage_CBC-55190.pdf", "GreenlineSupply_GHS-30418.jpg"]) {
    await page.goto(`${BASE}/#invoices`); await page.getByRole("button", { name: /All invoices/ }).click({ timeout: 2000 }).catch(() => {}); await page.getByLabel("Sample invoice").selectOption({ label: f });
    await page.getByRole("heading", { name: f }).waitFor({ timeout: 90000 }).catch(() => {});
    await sleep(1500); await shot("invoice-review-" + f.split("_")[0]);
  }
  await day("loss", "BL01", "2026-10-11"); await page.waitForSelector(".card"); await shot("loss-prevention-BL01");
  await page.goto(`${BASE}/#imports`); await shot("imports-quarantine-flags");
  await page.getByLabel("Status filter").selectOption("DUPLICATE_FILE"); await shot("imports-duplicate-file");
  await page.setViewportSize({ width: 820, height: 1180 });
  await day("dashboard", "BL01", "2026-10-06"); await shot("tablet-dashboard");
  await page.goto(`${BASE}/#transactions`); await shot("tablet-transactions");
  await browser.close();
} finally { stack.kill("SIGTERM"); await sleep(2000); }
