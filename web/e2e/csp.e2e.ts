/**
 * Serves the app with a strict script policy (no 'unsafe-eval'): Vega must still draw the chart,
 * because it is configured with the CSP-safe expression interpreter. Uses the conversation the
 * flows' chat test created, so it runs in the project that depends on the flows.
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { expect, SCREENSHOT_DIR, signIn, test } from "./fixtures";

// A document fulfilled by page.route has no address space, so Chromium's Local Network Access
// check would block its calls to the API on localhost; that check is not what this tests.
test.use({ launchOptions: { args: ["--disable-features=LocalNetworkAccessChecks"] } });

test("charts render under a CSP without unsafe-eval", async ({ page, consoleLog }) => {
  const stateFile = path.join(SCREENSHOT_DIR, "state.json");
  test.skip(!existsSync(stateFile), "needs the conversation from the real chat test");
  const { conversationId } = JSON.parse(readFileSync(stateFile, "utf8")) as { conversationId: string };
  // Sign in first (Keycloak's pages are not ours), then reload the app under the policy.
  await signIn(page, "alice", "/chat");
  await page.route("http://localhost:5173/**", async (route) => {
    if (route.request().resourceType() !== "document") return route.continue();
    const response = await route.fetch();
    return route.fulfill({
      response,
      headers: { ...response.headers(), "content-security-policy": "script-src 'self'; object-src 'none'; base-uri 'none'" },
    });
  });
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (event) => {
      console.error(`CSP violation: ${event.violatedDirective} ${event.blockedURI}`);
    });
  });
  await page.goto(`/chat/${conversationId}`);
  await expect(page.getByRole("button", { name: "Verified by code" }).last()).toBeVisible();
  const chart = page.locator(".vega-embed[role=graphics-document]").locator("svg, canvas").first();
  await expect(chart).toBeVisible({ timeout: 30_000 });
  await expect(page.locator(".vega-embed svg .mark-line path, .vega-embed svg .mark-symbol path").first()).toBeAttached();

  // The policy really is enforced: an inline script the page inserts is refused. (Code run
  // through DevTools, like page.evaluate, is exempt from CSP, so eval cannot be probed directly.)
  // That expected refusal is the only violation allowed; it is dropped before the console check.
  const ran = await page.evaluate(async () => {
    const script = document.createElement("script");
    script.textContent = "window.__cspProbe = true;";
    document.head.append(script);
    await new Promise((resolve) => setTimeout(resolve, 100));
    return (window as unknown as { __cspProbe?: boolean }).__cspProbe === true;
  });
  expect(ran, "the CSP should block inline scripts").toBe(false);
  consoleLog.errors = consoleLog.errors.filter(
    (e) => !/Executing inline script violates|CSP violation: script-src(-elem)? inline/.test(e),
  );
});
