import { defineConfig } from "@playwright/test";

// Browser tests run against their own throwaway stack (scripts/e2e_stack.py): separate DB schema, hub folders and ports.
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 10_000 },
  workers: 1,
  reporter: [["list"], ["html", { open: "never" }]],
  globalSetup: "./e2e/global-setup.ts",
  use: { baseURL: "http://127.0.0.1:8120", channel: "chrome", trace: "retain-on-failure", screenshot: "only-on-failure" },
  webServer: { command: "../.venv/bin/python ../scripts/e2e_stack.py", url: "http://127.0.0.1:8120/api/health", timeout: 120_000, reuseExistingServer: false },
});
