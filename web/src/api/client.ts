/** Fetch wrapper: base URL, bearer token, selected workspace, and the error envelope. */

import { config } from "../config";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
    readonly requestId: string | null = null,
  ) {
    super(message);
  }
}

export interface ClientContext {
  getToken: () => Promise<string | null>;
  getWorkspaceId: () => string | null;
}

let context: ClientContext = {
  getToken: async () => null,
  getWorkspaceId: () => null,
};

/** Wired once by the auth provider; kept outside React so plain functions can call the API. */
export function configureClient(next: ClientContext): void {
  context = next;
}

export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  const token = await context.getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const workspaceId = context.getWorkspaceId();
  if (workspaceId && !path.startsWith("/api/v1/me")) headers.set("X-Workspace-ID", workspaceId);
  const response = await fetch(`${config.apiUrl}${path}`, { ...init, headers });
  if (!response.ok) throw await toApiError(response);
  return response;
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const response = await apiFetch(path, { ...init, headers });
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export async function toApiError(response: Response): Promise<ApiError> {
  try {
    const body = (await response.json()) as {
      error?: { code?: string; message?: string; details?: Record<string, unknown>; request_id?: string };
    };
    const error = body.error ?? {};
    return new ApiError(
      response.status,
      error.code ?? "error",
      error.message ?? response.statusText,
      error.details ?? {},
      error.request_id ?? null,
    );
  } catch {
    return new ApiError(response.status, "error", response.statusText || "Request failed");
  }
}

/** Download a response body as a file (export, artifacts). */
export async function downloadFile(path: string, fallbackName: string): Promise<void> {
  const response = await apiFetch(path);
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? fallbackName;
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
