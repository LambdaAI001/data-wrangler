/**
 * Screenshots of every main screen at desktop (1440x900) and mobile (390x844), light and
 * dark, saved to e2e/screenshots/<viewport>-<theme>-<screen>.png for design review.
 * The chat screens use the conversation the flows' chat test created (state.json), or the
 * newest conversation that asked the e2e question.
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import type { Page } from "@playwright/test";

import { apiFetch } from "./api";
import { CHAT_QUESTION, DATASET_NAME, expect, SCREENSHOT_DIR, signIn, snap, test, useTheme, type ThemeName } from "./fixtures";

const VIEWPORTS = {
  desktop: { width: 1440, height: 900 },
  mobile: { width: 390, height: 844 },
} as const;
type ViewportName = keyof typeof VIEWPORTS;

async function chatConversationId(page: Page): Promise<string | null> {
  const stateFile = path.join(SCREENSHOT_DIR, "state.json");
  if (existsSync(stateFile)) {
    const { conversationId } = JSON.parse(readFileSync(stateFile, "utf8")) as { conversationId?: string };
    if (conversationId) return conversationId;
  }
  const list = await apiFetch<{ items: { id: string; title: string | null }[] }>(page, "GET", "/api/v1/conversations?limit=100");
  const prefix = CHAT_QUESTION.slice(0, 30).toLowerCase();
  return list?.items.find((c) => (c.title ?? "").toLowerCase().startsWith(prefix))?.id ?? null;
}

for (const viewport of Object.keys(VIEWPORTS) as ViewportName[]) {
  for (const theme of ["light", "dark"] as ThemeName[]) {
    const name = (screen: string) => `${viewport}-${theme}-${screen}`;

    test.describe(`${viewport} ${theme}`, () => {
      test.use({ viewport: VIEWPORTS[viewport], isMobile: viewport === "mobile", hasTouch: viewport === "mobile" });

      test("member screens", async ({ page }) => {
        test.setTimeout(180_000);
        await useTheme(page, theme);
        await page.goto("/");
        await expect(page.getByRole("button", { name: "Sign in with Britam SSO" })).toBeVisible();
        await snap(page, name("sign-in"));

        await signIn(page, "alice", "/chat");
        await expect(page.getByRole("heading", { name: "What would you like to know?" })).toBeVisible();
        await snap(page, name("chat-empty"));

        const conversationId = await chatConversationId(page);
        if (conversationId) {
          await page.goto(`/chat/${conversationId}`);
          await signInIfNeeded(page);
          const badge = page.getByRole("button", { name: "Verified by code" }).last();
          await expect(badge).toBeVisible({ timeout: 30_000 });
          await expect(page.locator(".vega-embed[role=graphics-document]").locator("svg, canvas").first()).toBeVisible({ timeout: 30_000 });
          await snap(page, name("chat-answer"));
          await badge.click();
          const panel = viewport === "mobile" ? page.getByRole("dialog") : page.getByRole("complementary", { name: "Results" });
          await expect(panel).toBeVisible();
          await panel.getByRole("tab", { name: "Chart" }).click();
          await expect(panel.locator("svg, canvas").first()).toBeVisible({ timeout: 30_000 });
          await snap(page, name("results-panel"));
          await panel.getByRole("tab", { name: "Code" }).click();
          await snap(page, name("results-panel-code"));
        } else {
          test.info().annotations.push({ type: "skipped", description: "no e2e conversation to screenshot" });
        }

        await page.goto("/datasets");
        await expect(page.getByRole("heading", { level: 1, name: "Datasets" })).toBeVisible();
        await snap(page, name("datasets"));

        const card = page.getByRole("link", { name: DATASET_NAME, exact: true }).first();
        if (await card.count()) {
          await card.click();
          await expect(page.locator("[data-testid=data-grid-canvas]")).toBeVisible({ timeout: 20_000 });
          await snap(page, name("dataset-detail"));
        }

        await page.goto("/connections");
        await expect(page.getByRole("heading", { level: 1, name: "Database connections" })).toBeVisible();
        await snap(page, name("connections"));

        await page.goto("/settings");
        await expect(page.getByRole("tab", { name: "Members" })).toBeVisible();
        await snap(page, name("settings-members"));
        await page.getByRole("tab", { name: "Usage & budget" }).click();
        await snap(page, name("settings-usage"));
        await page.getByRole("tab", { name: "Audit log" }).click();
        await snap(page, name("settings-audit"));

        if (viewport === "mobile") {
          await page.getByRole("button", { name: "Toggle navigation" }).click();
          await expect(page.getByRole("dialog")).toBeVisible();
          await snap(page, name("nav-sheet"));
          await page.keyboard.press("Escape");
        }
        await page.getByRole("button", { name: "Open command palette" }).click();
        await expect(page.getByRole("dialog")).toBeVisible();
        await snap(page, name("command-palette"));
      });

      test("platform admin screen", async ({ page }) => {
        await useTheme(page, theme);
        await signIn(page, "ops", "/admin");
        await expect(page.getByRole("heading", { level: 1, name: "Platform admin" })).toBeVisible();
        await expect(page.getByRole("table").first()).toBeVisible();
        await snap(page, name("admin"));
      });
    });
  }
}

/** page.goto keeps the tab's sessionStorage, so this is normally a no-op. */
async function signInIfNeeded(page: Page): Promise<void> {
  const button = page.getByRole("button", { name: "Sign in with Britam SSO" });
  if (await button.isVisible().catch(() => false)) await signIn(page, "alice", new URL(page.url()).pathname);
}
