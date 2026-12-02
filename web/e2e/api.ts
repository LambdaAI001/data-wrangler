/**
 * Calls the Bella API from inside a signed-in page, with that page's token and workspace.
 * Used only for test setup and cleanup (finding or deleting earlier e2e data).
 */
import type { Page } from "@playwright/test";

const API_URL = process.env.E2E_API_URL ?? "http://localhost:8000";

export async function apiFetch<T>(page: Page, method: string, path: string): Promise<T | null> {
  return page.evaluate(
    async ({ apiUrl, method, path }) => {
      const key = Object.keys(window.sessionStorage).find((k) => k.startsWith("oidc.user:"));
      const stored = key ? (JSON.parse(window.sessionStorage.getItem(key) ?? "{}") as { access_token?: string }) : {};
      const headers: Record<string, string> = { Authorization: `Bearer ${stored.access_token ?? ""}` };
      const workspace = window.localStorage.getItem("bella.workspace");
      if (workspace) headers["X-Workspace-ID"] = workspace;
      const response = await fetch(`${apiUrl}${path}`, { method, headers });
      if (!response.ok) throw new Error(`${method} ${path}: HTTP ${response.status}`);
      return response.status === 204 ? null : ((await response.json()) as T);
    },
    { apiUrl: API_URL, method, path },
  ) as Promise<T | null>;
}

interface Item {
  id: string;
  name?: string;
  title?: string | null;
}

export async function listDatasets(page: Page): Promise<Item[]> {
  return (await apiFetch<{ items: Item[] }>(page, "GET", "/api/v1/datasets?limit=200"))?.items ?? [];
}

export async function deleteDataset(page: Page, id: string): Promise<void> {
  await apiFetch(page, "DELETE", `/api/v1/datasets/${id}`);
}
