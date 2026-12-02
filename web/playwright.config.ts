/// <reference types="node" />
/**
 * End-to-end tests against the running local stack (docker compose: web :5173, api :8000,
 * Keycloak :8080). Not run in CI: they need the stack, a Keycloak realm with the demo users
 * and, for the chat test, a real NVIDIA API key. Run with `npm run e2e`.
 *
 * Files are named *.e2e.ts so Vitest (which picks up *.test / *.spec) never runs them.
 */
import { defineConfig, devices } from "@playwright/test";

const baseURL = process.env.E2E_BASE_URL ?? "http://localhost:5173";

export default defineConfig({
  testDir: "./e2e",
  testMatch: /.*\.e2e\.ts$/,
  outputDir: "./test-results",
  // One shared workspace and one real model: run in order, one at a time.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [["list"], ["html", { outputFolder: "playwright-report", open: "never" }]],
  use: {
    baseURL,
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    actionTimeout: 15_000,
    navigationTimeout: 30_000,
  },
  projects: [
    {
      name: "flows",
      testIgnore: /(screenshots|csp)\.e2e\.ts$/,
      use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
    },
    {
      // Runs after the flows: the CSP check and the chat screenshots use the conversation the
      // flows' chat test created.
      name: "screenshots",
      testMatch: /(csp|screenshots)\.e2e\.ts$/,
      dependencies: ["flows"],
      use: { ...devices["Desktop Chrome"] },
    },
  ],
});
