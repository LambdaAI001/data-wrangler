/**
 * Shared e2e helpers: Keycloak sign-in, theme control, and a console watcher that fails a
 * test on any browser error (and on any use of eval / new Function, which Vega must not
 * need: it is configured with the CSP-safe expression interpreter).
 */
import { expect, test as base, type ConsoleMessage, type Page } from "@playwright/test";
import { appendFileSync, mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const SCREENSHOT_DIR = path.join(path.dirname(fileURLToPath(import.meta.url)), "screenshots");
mkdirSync(SCREENSHOT_DIR, { recursive: true });

export const USERS = {
  alice: { username: "alice", password: "alice" },
  ops: { username: "ops", password: "ops" },
} as const;
export type UserName = keyof typeof USERS;

export type ThemeName = "light" | "dark";

/** Console lines that are not app defects (browser noise we cannot control). */
const IGNORED = [
  /Download the React DevTools/i,
  // Keycloak's own pages log these; they are not part of Bella.
  /localhost:8080/,
];

export interface ConsoleLog {
  errors: string[];
  warnings: string[];
  evalCalls: string[];
}

function describe(message: ConsoleMessage): string {
  const loc = message.location();
  return `${message.text()}${loc.url ? ` (${loc.url}:${loc.lineNumber})` : ""}`;
}

/** Wraps eval and Function so any dynamic code generation is recorded (and reported). */
const EVAL_PROBE = `(() => {
  const record = (kind) => {
    const stack = String(new Error().stack);
    if (stack.includes("UtilityScript")) return; // Playwright's own page.evaluate
    (window.__bellaEvalCalls ||= []).push(kind + ": " + stack);
  };
  const realEval = window.eval;
  window.eval = function (src) { record("eval"); return realEval(src); };
  const RealFunction = window.Function;
  const Wrapped = function (...args) { record("Function"); return RealFunction(...args); };
  Wrapped.prototype = RealFunction.prototype;
  window.Function = Wrapped;
})();`;

export async function evalCalls(page: Page): Promise<string[]> {
  return page.evaluate(() => (window as unknown as { __bellaEvalCalls?: string[] }).__bellaEvalCalls ?? []);
}

/** Sets the theme before the app loads (the app reads localStorage "bella-theme"). */
export async function useTheme(page: Page, theme: ThemeName): Promise<void> {
  await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
  await page.addInitScript((value) => {
    try {
      window.localStorage.setItem("bella-theme", value);
    } catch {
      // ignore
    }
  }, theme);
}

/**
 * Signs in through Keycloak. Tokens live in sessionStorage, so every new page signs in;
 * after the first login Keycloak's SSO cookie usually skips the password form.
 */
export async function signIn(page: Page, user: UserName = "alice", landing = "/chat"): Promise<void> {
  await page.goto(landing);
  await page.getByRole("button", { name: "Sign in with Britam SSO" }).click();
  // Either Keycloak's form, or (with an SSO cookie) straight back through /callback.
  await page.waitForURL((url) => url.port === "8080" || url.pathname.startsWith("/callback"), {
    timeout: 30_000,
  });
  if (new URL(page.url()).port === "8080") {
    await page.locator("#username").fill(USERS[user].username);
    await page.locator("#password").fill(USERS[user].password);
    await page.locator("#kc-login").click();
  }
  await page.waitForURL((url) => url.port === "5173" && !url.pathname.startsWith("/callback"), {
    timeout: 30_000,
  });
  // The shell is up once the sidebar toggle renders (every page has one, phones included).
  await expect(page.getByRole("button", { name: "Toggle navigation" })).toBeVisible({ timeout: 30_000 });
}

/** Waits until fonts, images and pending network have settled, for stable screenshots. */
export async function settle(page: Page): Promise<void> {
  await page.waitForLoadState("networkidle").catch(() => undefined);
  await page.evaluate(() => document.fonts.ready.then(() => undefined));
  await page.waitForTimeout(400);
}

export async function snap(page: Page, name: string, fullPage = false): Promise<string> {
  await settle(page);
  const file = path.join(SCREENSHOT_DIR, `${name}.png`);
  await page.screenshot({ path: file, fullPage });
  return file;
}

type Fixtures = { consoleLog: ConsoleLog };

/** `test` with an automatic console watcher: errors and eval use fail the test. */
export const test = base.extend<Fixtures>({
  consoleLog: [
    async ({ page }, use, testInfo) => {
      const log: ConsoleLog = { errors: [], warnings: [], evalCalls: [] };
      await page.addInitScript(EVAL_PROBE);
      page.on("console", (message) => {
        const text = describe(message);
        if (IGNORED.some((re) => re.test(text))) return;
        if (message.type() === "error") log.errors.push(text);
        else if (message.type() === "warning") log.warnings.push(text);
      });
      page.on("pageerror", (error) => log.errors.push(`pageerror: ${error.message}`));
      await use(log);
      try {
        if (!page.isClosed()) log.evalCalls.push(...(await evalCalls(page)));
      } catch {
        // the page may have navigated away mid-evaluate; the calls were recorded per page
      }
      if (log.warnings.length) {
        await testInfo.attach("console-warnings", { body: log.warnings.join("\n"), contentType: "text/plain" });
        // Also collected in one file (gitignored) for review across the whole run.
        appendFileSync(
          path.join(SCREENSHOT_DIR, "console-warnings.log"),
          `## ${testInfo.titlePath.join(" > ")}\n${log.warnings.join("\n")}\n\n`,
        );
      }
      expect(log.errors, "browser console errors").toEqual([]);
      expect(log.evalCalls, "eval / new Function calls (Vega must use the interpreter)").toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

/** 24 months x 3 regions of sales, with a date column. Region growth rates differ. */
export function salesCsv(): string {
  const regions: [string, number, number][] = [
    ["North", 1200, 0.012],
    ["South", 950, 0.031],
    ["West", 1400, 0.004],
  ];
  const lines = ["date,region,units,sales_kes"];
  for (let m = 0; m < 24; m += 1) {
    const year = 2024 + Math.floor(m / 12);
    const month = String((m % 12) + 1).padStart(2, "0");
    for (const [region, base, growth] of regions) {
      const season = 1 + 0.05 * Math.sin((m / 12) * 2 * Math.PI);
      const sales = Math.round(base * (1 + growth) ** m * season * 100) / 100;
      const units = Math.round(sales / 12);
      lines.push(`${year}-${month}-01,${region},${units},${sales.toFixed(2)}`);
    }
  }
  return `${lines.join("\n")}\n`;
}

export const DATASET_FILE = "e2e_regional_sales.csv";
export const DATASET_NAME = "e2e_regional_sales";
export const CHAT_QUESTION =
  "Show monthly sales by region as a line chart and tell me which region grew fastest.";
