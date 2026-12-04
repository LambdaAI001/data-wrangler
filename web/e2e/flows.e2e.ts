/**
 * The main user journeys against the live stack, in order: sign-in, shell, palette, theme,
 * upload, dataset detail, connections, workspace settings, platform admin, and one real chat
 * question (real NVIDIA model, so it is asked once per run, with one retry for a transient
 * failure; E2E_CHAT_ATTEMPTS sets the number of tries, default 2). Set E2E_SKIP_CHAT=1 to
 * leave the model out.
 */
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

import { deleteDataset, listDatasets } from "./api";
import {
  CHAT_QUESTION,
  DATASET_FILE,
  DATASET_NAME,
  expect,
  salesCsv,
  SCREENSHOT_DIR,
  signIn,
  snap,
  test,
} from "./fixtures";

test.describe.configure({ mode: "serial" });

test("sign-in screen leads through Keycloak to the chat", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Meet Bella/ })).toBeVisible();
  await expect(page.getByAltText(/Bella, Britam's AI assistant/)).toBeVisible();
  await signIn(page);
  await expect(page).toHaveURL(/\/chat$/);
  await expect(page.getByRole("heading", { name: "What would you like to know?" })).toBeVisible();
});

test("shell navigation reaches every page", async ({ page }) => {
  await signIn(page);
  const nav = page.getByRole("navigation").or(page.locator("[data-sidebar=sidebar]")).first();
  await nav.getByRole("link", { name: "Datasets" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Datasets" })).toBeVisible();
  await nav.getByRole("link", { name: "Connections" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Database connections" })).toBeVisible();
  await nav.getByRole("link", { name: "Workspace" }).click();
  await expect(page).toHaveURL(/\/settings$/);
  await expect(page.getByRole("tab", { name: "Members" })).toBeVisible();
  await nav.getByRole("link", { name: "New chat" }).click();
  await expect(page.getByRole("heading", { name: "What would you like to know?" })).toBeVisible();
  // Collapsing the sidebar keeps the icon rail.
  await page.getByRole("button", { name: "Toggle navigation" }).click();
  await expect(page.locator("[data-state=collapsed]").first()).toBeVisible();
  await page.getByRole("button", { name: "Toggle navigation" }).click();
  await expect(page.locator("[data-state=expanded]").first()).toBeVisible();
});

test("command palette opens with Ctrl+K and navigates", async ({ page }) => {
  await signIn(page);
  await page.keyboard.press("Control+K");
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await dialog.getByRole("combobox").fill("connections");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/connections$/);
  await expect(dialog).toBeHidden();
  // The header button opens it too, and Escape closes it.
  await page.getByRole("button", { name: "Open command palette" }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toBeHidden();
});

test("theme can be switched to dark and back to light", async ({ page }) => {
  await signIn(page);
  const html = page.locator("html");
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitemradio", { name: "Dark" }).click();
  await expect(html).toHaveClass(/\bdark\b/);
  await page.getByRole("button", { name: "Account menu" }).click();
  await page.getByRole("menuitemradio", { name: "Light" }).click();
  await expect(html).not.toHaveClass(/\bdark\b/);
  await page.reload();
  await expect(html).not.toHaveClass(/\bdark\b/);
});

test("a CSV upload becomes a ready dataset", async ({ page }) => {
  await signIn(page, "alice", "/datasets");
  await expect(page.getByRole("heading", { level: 1, name: "Datasets" })).toBeVisible();
  // Start clean: remove datasets left by earlier runs.
  for (const d of await listDatasets(page)) {
    if (d.name === DATASET_NAME || d.name === DATASET_FILE) await deleteDataset(page, d.id);
  }
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "Datasets" })).toBeVisible();
  await page.getByLabel("Choose files to upload").setInputFiles({
    name: DATASET_FILE,
    mimeType: "text/csv",
    buffer: Buffer.from(salesCsv()),
  });
  const card = page.getByRole("listitem").filter({ hasText: DATASET_FILE }).first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  await expect(card).toContainText(/ready/i, { timeout: 60_000 });
  await expect(card).toContainText("72"); // rows
});

test("dataset detail shows the profile and the data grid", async ({ page }) => {
  await signIn(page, "alice", "/datasets");
  await page.getByRole("link", { name: DATASET_NAME, exact: true }).first().click();
  await expect(page).toHaveURL(/\/datasets\/[0-9a-f-]+$/);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(DATASET_NAME);
  await expect(page.getByRole("heading", { name: /Columns/ })).toBeVisible();
  await expect(page.getByText("sales_kes").first()).toBeVisible();
  const grid = page.locator("[data-testid=data-grid-canvas]");
  await expect(grid).toBeVisible({ timeout: 20_000 });
});

test("glossary terms and column descriptions can be added, edited and removed", async ({ page }) => {
  const term = `E2E margin ${Date.now()}`;
  await signIn(page, "alice", "/glossary");
  await expect(page.getByRole("heading", { level: 1, name: "Glossary" })).toBeVisible();
  await page.getByRole("button", { name: "Add term" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Term").fill(term);
  await dialog.getByLabel("Definition").fill("Sales minus cost of goods, divided by sales (sales_kes).");
  await dialog.getByLabel("Other names (optional)").fill("GM, gross margin");
  await dialog.getByRole("button", { name: "Add term" }).click();
  await expect(page.getByRole("heading", { name: term })).toBeVisible();
  await snap(page, "glossary");
  await page.getByRole("button", { name: `Edit ${term}` }).click();
  await page.getByRole("dialog").getByLabel("Definition").fill("Gross profit / sales_kes.");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByText("Gross profit / sales_kes.")).toBeVisible();
  await page.getByRole("button", { name: `Delete ${term}` }).click();
  await page.getByRole("alertdialog").getByRole("button", { name: "Delete term" }).click();
  await expect(page.getByRole("heading", { name: term })).toHaveCount(0);

  await page.goto("/datasets");
  await page.getByRole("link", { name: DATASET_NAME, exact: true }).first().click();
  await page.getByRole("button", { name: "Add a description of sales_kes" }).click();
  await page.getByLabel("Description of sales_kes").fill("Monthly sales in Kenyan shillings");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Monthly sales in Kenyan shillings")).toBeVisible();
  await snap(page, "column-description");
  await page.getByRole("button", { name: "Edit the description of sales_kes" }).click();
  await page.getByLabel("Description of sales_kes").fill("");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("button", { name: "Add a description of sales_kes" })).toBeVisible();
});

test("connections page lists connections or the empty state", async ({ page }) => {
  await signIn(page, "alice", "/connections");
  await expect(page.getByRole("heading", { level: 1, name: "Database connections" })).toBeVisible();
  await expect(
    page.getByText("No connections yet").or(page.getByRole("button", { name: /^Edit / }).first()),
  ).toBeVisible();
});

test("workspace settings tabs all load", async ({ page }) => {
  await signIn(page, "alice", "/settings");
  await page.getByRole("tab", { name: "Members" }).click();
  await expect(page.getByText("alice@example.com").first()).toBeVisible();
  await page.getByRole("tab", { name: "Usage & budget" }).click();
  await expect(page.getByRole("tabpanel")).toContainText(/this month/i);
  await page.getByRole("tab", { name: "Audit log" }).click();
  await expect(page.getByRole("tabpanel")).toBeVisible();
  await expect(page.getByRole("tabpanel")).not.toContainText(/something went wrong/i);
});

test("platform admin page works for ops", async ({ page }) => {
  await signIn(page, "ops", "/admin");
  await expect(page.getByRole("heading", { level: 1, name: "Platform admin" })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Workspaces" })).toBeVisible();
  await expect(page.getByRole("table").first()).toBeVisible();
  await page.getByRole("tab", { name: "Users" }).click();
  await expect(page.getByRole("table").first()).toContainText("alice@example.com");
});

/** Records the streaming draft's text length over time (the draft is aria-busy while it streams). */
async function watchDraft(page: import("@playwright/test").Page): Promise<void> {
  await page.evaluate(() => {
    const samples: number[] = [];
    (window as unknown as { __draftSamples: number[] }).__draftSamples = samples;
    const record = () => {
      const busy = document.querySelectorAll("[aria-busy=true]");
      const draft = busy[busy.length - 1];
      const length = draft?.textContent?.trim().length ?? 0;
      if (length > 0 && samples.at(-1) !== length) samples.push(length);
    };
    new MutationObserver(record).observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true });
  });
}

test("one real chat question streams an answer with an interactive chart", async ({ page }) => {
  test.skip(process.env.E2E_SKIP_CHAT === "1", "E2E_SKIP_CHAT=1");
  // The server stops a turn after 10 minutes (agent_run_timeout_s), so wait a little longer:
  // a stopped turn then shows its error and counts as a failed attempt.
  const attempts = Number(process.env.E2E_CHAT_ATTEMPTS ?? "2");
  const perAttempt = 11 * 60_000;
  test.setTimeout(attempts * perAttempt + 3 * 60_000);
  await signIn(page, "alice", "/chat");
  await expect(page.getByRole("heading", { name: "What would you like to know?" })).toBeVisible();

  let attempt = 0;
  for (;;) {
    attempt += 1;
    await page.goto("/chat");
    const chip = page.getByRole("list", { name: "Datasets" }).getByRole("button", { name: DATASET_NAME }).first();
    await chip.click();
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("heading", { name: "Using 1 selected dataset" })).toBeVisible();
    await page.getByRole("textbox", { name: "Message Bella" }).fill(CHAT_QUESTION);
    await page.getByRole("button", { name: "Send" }).click();
    await expect(page).toHaveURL(/\/chat\/[0-9a-f-]+$/);
    await watchDraft(page);

    const done = page.getByRole("button", { name: /Verified by code|Not verified/ });
    const failed = page.getByRole("alert").filter({ hasNotText: /^$/ });
    const outcome = await Promise.race([
      done.waitFor({ timeout: perAttempt }).then(() => "answer" as const),
      failed.first().waitFor({ timeout: perAttempt }).then(() => "error" as const),
    ]);
    if (outcome === "answer") break;
    const message = await failed.first().innerText();
    if (attempt >= attempts) throw new Error(`The chat turn failed (attempt ${attempt}): ${message}`);
    test.info().annotations.push({ type: "retry", description: `first attempt failed: ${message}` });
  }

  const conversationId = page.url().split("/").at(-1)!;
  writeFileSync(path.join(SCREENSHOT_DIR, "state.json"), JSON.stringify({ conversationId }));

  // 1. The answer streamed: the draft grew in several steps before the final answer.
  const samples = await page.evaluate(() => (window as unknown as { __draftSamples: number[] }).__draftSamples);
  test.info().annotations.push({ type: "draft lengths", description: samples.join(", ") });
  expect(samples.length, "answer_delta should grow the draft more than once").toBeGreaterThan(1);

  // 2. Verified badge, and 3. an interactive Vega chart (svg or canvas, not an <img>).
  await expect(page.getByRole("button", { name: "Verified by code" })).toBeVisible();
  await expect(page.locator(".vega-embed[role=graphics-document]").locator("svg, canvas").first()).toBeVisible({ timeout: 30_000 });
  // Not a static image, and labelled from the chart title rather than Vega's generic text.
  await expect(page.locator("figure img")).toHaveCount(0);
  await expect(page.locator(".vega-embed").first()).not.toHaveAttribute("aria-label", "Vega visualization");
  // 4. Follow-up suggestions arrive after the answer; wait so the next test finds them saved.
  await expect(page.getByRole("region", { name: "Related questions" }).last()).toBeVisible({ timeout: 90_000 });
});

/** Re-opens the saved answer (no model call): timeline code, chart, results panel. */
test("the saved answer shows its code, chart and results panel", async ({ page }) => {
  const stateFile = path.join(SCREENSHOT_DIR, "state.json");
  test.skip(!existsSync(stateFile), "needs the conversation from the real chat test");
  const { conversationId } = JSON.parse(readFileSync(stateFile, "utf8")) as { conversationId: string };
  await signIn(page, "alice", `/chat/${conversationId}`);
  await expect(page).toHaveURL(new RegExp(`/chat/${conversationId}$`));
  await expect(page.getByRole("button", { name: "Verified by code" }).last()).toBeVisible();

  // Sources: the dataset the code read, linking to its page.
  await expect(page.getByLabel("Sources").last().getByRole("link", { name: new RegExp(DATASET_NAME) })).toBeVisible();
  // Related: the follow-up questions saved with the answer.
  const related = page.getByRole("region", { name: "Related questions" });
  await expect(related).toBeVisible();
  expect(await related.getByRole("button").count()).toBeGreaterThan(0);
  // Feedback on the latest answer: a thumbs-up is saved, survives a reload, and can be
  // undone. (People may have used this conversation since, so start from "not rated".)
  const thumbUp = () => page.getByRole("button", { name: /^Helpful/ }).last();
  if ((await thumbUp().getAttribute("aria-pressed")) === "true") {
    await thumbUp().click();
    await expect(thumbUp()).toHaveAttribute("aria-pressed", "false");
  }
  await thumbUp().click();
  await expect(thumbUp()).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(thumbUp()).toHaveAttribute("aria-pressed", "true");
  await thumbUp().click();
  await expect(thumbUp()).toHaveAttribute("aria-pressed", "false");

  // The step timeline (collapsed for a saved answer) shows the code that ran.
  await page.getByRole("button", { name: /^Worked through \d+ steps?/ }).last().click();
  const steps = page.getByRole("list", { name: "Steps" }).last();
  await expect(steps).toBeVisible();
  await steps.getByRole("button", { name: /Ran code|Built a chart/ }).first().click();
  await expect(steps.locator("pre").first()).toBeVisible({ timeout: 15_000 });

  // An interactive Vega chart rendered (svg or canvas inside the chart viewer).
  const chart = page.locator(".vega-embed[role=graphics-document]").locator("svg, canvas").first();
  await expect(chart).toBeVisible({ timeout: 30_000 });

  // The results panel opens from the verified badge (Code tab), and shows the chart too.
  await page.getByRole("button", { name: "Verified by code" }).last().click();
  const panel = page.getByRole("complementary", { name: "Results" });
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("tab", { name: "Code", selected: true })).toBeVisible();
  await expect(panel.locator("pre").first()).toBeVisible();
  await panel.getByRole("tab", { name: "Chart" }).click();
  await expect(panel.locator("svg, canvas").first()).toBeVisible({ timeout: 30_000 });
  await panel.getByRole("button", { name: "Close results panel" }).click();
  await expect(panel).toBeHidden();
});
