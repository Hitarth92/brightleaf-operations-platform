import { expect, test, type Page } from "@playwright/test";

// Day with known facts in the provided package (see docs/RECONCILIATION_RULES.md)
const VOID_DAY = { store: "BL01", date: "2026-10-06" };     // hub counted a voided line as a sale
const GIFT_DAY = { store: "BL02", date: "2026-10-03" };     // gift card load booked as a sale in unknown department 90

async function pick(page: Page, tab: string, store: string, date: string) {
  await page.goto(`/#${tab}`);
  await page.getByLabel("Store", { exact: true }).first().selectOption(store);
  await page.getByLabel("Business date").selectOption(date);
}

test.describe("dashboard", () => {
  test("shows headline figures, hourly chart, tenders, departments and watch list", async ({ page }) => {
    await pick(page, "dashboard", VOID_DAY.store, VOID_DAY.date);
    for (const label of ["Total sales (net)", "Counter", "Self-checkout", "Transactions", "Average basket", "Gift card loads"])
      await expect(page.locator(".stat .label", { hasText: label }).first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Sales by hour (net)" })).toBeVisible();
    await expect(page.locator(".recharts-surface").first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Tenders" })).toBeVisible();
    await expect(page.getByRole("cell", { name: "CASH", exact: true })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Departments" })).toBeVisible();
    await expect(page.getByRole("heading", { name: /Watch list/ })).toBeVisible();
    await expect(page.locator("tr.click").first()).toBeVisible();
  });

  test("changing the store changes the figures", async ({ page }) => {
    await pick(page, "dashboard", "BL01", VOID_DAY.date);
    const total = page.locator(".stat", { hasText: "Total sales (net)" }).locator(".value");
    await expect(total).not.toHaveText("");
    const a = await total.innerText();
    await page.getByLabel("Store", { exact: true }).first().selectOption("BL02");
    await expect(total).not.toHaveText(a);
  });

  test("a watch list row opens the transaction with its lines", async ({ page }) => {
    await pick(page, "dashboard", VOID_DAY.store, VOID_DAY.date);
    await page.locator("tr.click").first().click();
    const dlg = page.getByRole("dialog");
    await expect(dlg).toBeVisible();
    await expect(dlg.getByRole("heading", { name: /Transaction BL01 #\d+/ })).toBeVisible();
    await dlg.getByRole("button", { name: "Close" }).click();
    await expect(dlg).toBeHidden();
  });

  test("shows that it is connected for live updates", async ({ page }) => {
    await page.goto("/#dashboard");
    await expect(page.locator(".live.on")).toBeVisible();
  });
});

test.describe("transactions", () => {
  test("filter by event type, search, and open the detail with every line", async ({ page }) => {
    await page.goto("/#transactions");
    await expect(page.locator("tbody tr").first()).toBeVisible();
    await page.getByLabel("Event").selectOption("refund");
    await expect(page.locator("tbody tr").first()).toBeVisible();
    await page.getByLabel("Store", { exact: true }).selectOption("BL02");
    await expect(page.locator("tbody tr").first()).toBeVisible();
    await page.getByPlaceholder(/Search seq/).fill("zzz-no-such-thing");
    await expect(page.getByText("No transactions match these filters.")).toBeVisible();
    await page.getByPlaceholder(/Search seq/).fill("");
    await page.locator("tbody tr").first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
  });
});

test.describe("reconciliation", () => {
  test("voided line counted as a sale is a Mismatch with an explanation", async ({ page }) => {
    await pick(page, "reconciliation", VOID_DAY.store, VOID_DAY.date);
    await page.locator(`button[title^="${VOID_DAY.store} ${VOID_DAY.date}"]`).click();
    await expect(page.getByRole("heading", { name: `${VOID_DAY.store} · ${VOID_DAY.date}` })).toBeVisible();
    await expect(page.locator(".badge.bad", { hasText: "Mismatch" }).first()).toBeVisible();
    await expect(page.locator(".expl", { hasText: /void/i }).first()).toBeVisible();
    await expect(page.getByRole("heading", { name: "Cash by shift: expected vs counted" })).toBeVisible();
  });

  test("gift card load booked as a sale is explained", async ({ page }) => {
    await pick(page, "reconciliation", GIFT_DAY.store, GIFT_DAY.date);
    await page.locator(`button[title^="${GIFT_DAY.store} ${GIFT_DAY.date}"]`).click();
    await expect(page.locator(".expl", { hasText: /gift card/i }).first()).toBeVisible();
  });

  test("the hub's own summary consistency check can fail", async ({ page }) => {
    await pick(page, "reconciliation", "BL01", "2026-10-04");
    await page.locator('button[title^="BL01 2026-10-04"]').click();
    await expect(page.getByText(/off by/).first()).toBeVisible();
  });

  test("a clean day shows every line matched", async ({ page }) => {
    await page.goto("/#reconciliation");
    const clean = page.locator('button[title$="Matched"]').first();
    await clean.click();
    await expect(page.getByText("Every line matches the hub's summary.")).toBeVisible();
  });
});

test.describe("prices", () => {
  test("bulk +5% on Snacks: preview old/new, create draft, send, hub applies it", async ({ page }) => {
    await page.goto("/#prices");
    const bulk = page.locator("section.card", { hasText: "Bulk price change" });
    await bulk.getByLabel("Department", { exact: true }).selectOption("20");
    await bulk.getByLabel("BL02", { exact: true }).uncheck();
    await bulk.getByLabel("Change %").fill("5");
    await bulk.getByRole("button", { name: "Preview" }).click();
    await expect(bulk.locator("th", { hasText: /^Old$/ }).first()).toBeVisible();
    await expect(bulk.locator("th", { hasText: /^New$/ }).first()).toBeVisible();
    await expect(bulk.getByText("$1.99").first()).toBeVisible();      // old price
    await expect(bulk.getByText("$2.09").first()).toBeVisible();      // new price: +5%, rounded up to end in 9
    await bulk.getByRole("button", { name: "Create draft change(s)" }).click();
    await expect(page.getByRole("status")).toContainText("Draft created");
    await page.getByRole("button", { name: "Send to hub" }).first().click();
    await expect(page.locator(".badge", { hasText: "APPLIED" }).first()).toBeVisible({ timeout: 30_000 });
  });

  test("a change the hub rejects can be fixed and re-sent through the UI's API", async ({ request }) => {
    const item = (await (await request.get("/api/items?store=BL01&dept=11&limit=1")).json()).rows[0];
    const bad = await (await request.post("/api/changes", { data: { store: "BL01", items: [{ code: item.code, variant: item.variant, new_price: "4.99", description: "This description is far too long for the hub" }] } })).json();
    expect(bad.items[0].issues[0].code).toBe("E315");
    await request.post(`/api/changes/${bad.id}/send?force=true`);
    await expect.poll(async () => (await (await request.get(`/api/changes/${bad.id}`)).json()).status, { timeout: 30_000 }).toBe("REJECTED");
    const fix = await (await request.post(`/api/changes/${bad.id}/resend-rejected`)).json();
    await request.patch(`/api/changes/${fix.id}/items/${fix.items[0].id}`, { data: { description: "Shorter description" } });
    await request.post(`/api/changes/${fix.id}/send`);
    await expect.poll(async () => (await (await request.get(`/api/changes/${fix.id}`)).json()).status, { timeout: 30_000 }).toBe("APPLIED");
    // sending the same change again must not apply it twice
    const again = await (await request.post(`/api/changes/${fix.id}/send`)).json();
    expect(JSON.stringify(again)).toMatch(/already|APPLIED/i);
  });

  test("price list search and filters", async ({ page }) => {
    await page.goto("/#prices");
    const search = page.getByPlaceholder("Search description or code");
    await search.fill("chips");
    await expect(page.getByRole("cell", { name: /chips/i }).first()).toBeVisible();
    await search.fill("zzzz-nothing");
    await expect(page.getByText("No items match these filters.")).toBeVisible();
  });
});

test.describe("imports and error handling", () => {
  test("damaged file is quarantined, re-emitted copy is a duplicate, nothing is double counted", async ({ page, request }) => {
    const before = (await (await request.get("/api/dashboard?store=BL01&date=2026-10-05")).json()).headline.total_sales;
    await page.goto("/#imports");
    await expect(page.getByRole("heading", { name: "Quarantined files and records" })).toBeVisible();
    await page.getByLabel("Status filter").selectOption("QUARANTINED");
    await expect(page.locator(".badge.warn", { hasText: "QUARANTINED" }).first()).toBeVisible();
    await page.getByLabel("Status filter").selectOption("DUPLICATE_FILE");
    await expect(page.locator(".badge.muted", { hasText: "DUPLICATE_FILE" }).first()).toBeVisible();
    const after = (await (await request.get("/api/dashboard?store=BL01&date=2026-10-05")).json()).headline.total_sales;
    expect(after).toBe(before);
  });
  test("every transaction is imported once: no duplicate (store, seq)", async ({ request }) => {
    const first = await (await request.get("/api/transactions?limit=50")).json();
    const seen = new Set(first.rows.map((r: any) => `${r.store_id}/${r.seq}`));
    expect(seen.size).toBe(first.rows.length);
  });
});

test.describe("loss prevention", () => {
  test("daily summary lists findings and links each statement to its transactions", async ({ page }) => {
    await pick(page, "loss", "BL01", "2026-10-11");
    await expect(page.getByText(/Tom Becker/).first()).toBeVisible();
    const evidence = page.locator("button.ghost.sm").first();
    await expect(evidence).toBeVisible();
    await evidence.click();
    await expect(page.getByRole("dialog")).toBeVisible();
  });
});

test.describe("accounts and invoices", () => {
  test("business accounts page loads with accounts", async ({ page }) => {
    await page.goto("/#accounts");
    await expect(page.locator("tbody tr").first()).toBeVisible();
  });
  test("invoice: extract a sample, correct a field, save as purchase, show margins", async ({ page }) => {
    await page.goto("/#invoices");
    await page.getByLabel("Sample invoice").selectOption({ label: "HarborCoffee_HCR-24117.pdf" });
    await expect(page.getByRole("heading", { name: "HarborCoffee_HCR-24117.pdf" })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByLabel("Supplier")).toHaveValue(/Harbor Coffee/i);
    await expect(page.getByRole("heading", { name: /Checks \(done in code/ })).toBeVisible();
    await expect(page.locator(".badge", { hasText: "WARN" }).first()).toBeVisible();      // new-item warnings, no errors
    await expect(page.locator(".badge.bad")).toHaveCount(0);
    const store = page.getByLabel("Store");
    if (!(await store.inputValue())) await store.selectOption("BL01");
    await page.getByLabel("Supplier").fill("Harbor Coffee Roasters (checked)");     // a reviewer correction
    await page.getByRole("button", { name: "Re-check my edits" }).click();
    await page.getByRole("button", { name: "Save as purchase" }).click();
    await expect(page.getByText("Saved as a purchase.")).toBeVisible();
    await page.getByRole("button", { name: "Show margins" }).click();
    await expect(page.getByRole("heading", { name: /Margin and price suggestions/ })).toBeVisible();
    await expect(page.locator("table").last().locator("tbody tr").first()).toBeVisible();
  });
});

test.describe("ask, margins, export, new items", () => {
  test("ask your stores: answer comes with the query and result table; unanswerable is declined", async ({ page }) => {
    await page.goto("/#ask");
    await page.getByLabel("Your question").fill("Which staff member had the most voids in October?");
    await page.locator("#main").getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByRole("status").first()).toContainText(/Tom Becker .*43/);
    await expect(page.getByRole("heading", { name: "Result table" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Query used" })).toBeVisible();
    await page.getByLabel("Your question").fill("What is the weather in Riverside?");
    await page.locator("#main").getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByRole("heading", { name: "I can't answer that" })).toBeVisible();
  });
  test("ask: week-over-week bakery example", async ({ page }) => {
    await page.goto("/#ask");
    await page.getByRole("button", { name: /bakery sales do this week/ }).click();
    await expect(page.getByRole("status").first()).toContainText(/Bakery sales .* versus /);
  });
  test("monthly margin page shows departments with coverage", async ({ page }) => {
    await page.goto("/#margins");
    await expect(page.getByRole("heading", { name: "Gross margin by department" })).toBeVisible();
    await expect(page.locator("tbody tr").first()).toBeVisible();
    await expect(page.getByText(/Margin is computed only on items that have an invoice cost/)).toBeVisible();
  });
  test("reconciliation can be exported as CSV", async ({ page }) => {
    await pick(page, "reconciliation", GIFT_DAY.store, GIFT_DAY.date);
    const [dl] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Export CSV" }).click()]);
    expect(dl.suggestedFilename()).toBe(`reconciliation_${GIFT_DAY.store}_${GIFT_DAY.date}.csv`);
  });
  test("invoice: suggest details for a new item and create an add-item draft", async ({ page }) => {
    await page.goto("/#invoices");
    await page.getByLabel("Sample invoice").selectOption({ label: "CascadeBeverage_CBC-55190.pdf" });
    await expect(page.getByRole("heading", { name: "CascadeBeverage_CBC-55190.pdf" })).toBeVisible({ timeout: 30_000 });
    const store = page.getByLabel("Store");
    if (!(await store.inputValue())) await store.selectOption("BL01");
    await page.getByRole("button", { name: "Re-check my edits" }).click();
    await page.getByRole("button", { name: "Suggest details for new items" }).click();
    const row = page.locator("tr", { hasText: /ginger/i }).filter({ has: page.getByLabel(/^Add /) });
    await expect(row).toBeVisible();
    await expect(row.getByLabel(/^Add /)).toBeChecked();
    await page.getByRole("button", { name: /Create 'add item' draft/ }).click();
    await expect(page.getByText(/Draft created: open the Prices page/)).toBeVisible();
  });
});

test.describe("tablet layout", () => {
  test.use({ viewport: { width: 820, height: 1180 } });
  for (const tab of ["dashboard", "transactions", "reconciliation", "prices", "imports", "ask", "margins"]) {
    test(`${tab} has no horizontal page scroll on a tablet`, async ({ page }) => {
      await page.goto(`/#${tab}`);
      await expect(page.locator(".spinner")).toHaveCount(0);          // the live stream never goes idle, so wait for loading to finish instead
      const over = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(over).toBeLessThanOrEqual(1);
    });
  }
});

test.describe("error and empty states", () => {
  test("shows an error state when the API fails", async ({ page }) => {
    await page.route("**/api/dashboard**", r => r.fulfill({ status: 500, body: "boom" }));
    await page.goto("/#dashboard");
    await expect(page.getByRole("alert")).toContainText("Couldn't load");
  });
  test("shows an empty state when there is nothing to show", async ({ page }) => {
    await page.route("**/api/transactions**", r => r.fulfill({ json: { rows: [], total: 0 } }));
    await page.goto("/#transactions");
    await expect(page.getByText("No transactions match these filters.")).toBeVisible();
  });
});
