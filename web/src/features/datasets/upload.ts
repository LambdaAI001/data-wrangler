/**
 * Dataset upload with progress. fetch() cannot report upload progress, so this one call uses
 * XMLHttpRequest, with the same headers and error envelope as the API client.
 */

import { ApiError, toApiError } from "../../api/client";
import { userManager } from "../../auth";
import { config } from "../../config";

export interface UploadOptions {
  workspaceId: string;
  /** Called with 0..1 as the body is sent. */
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
  /** Injectable for tests. */
  getToken?: () => Promise<string | null>;
}

async function defaultToken(): Promise<string | null> {
  const user = await userManager.getUser();
  return user && !user.expired ? user.access_token : null;
}

export async function uploadDataset(file: File, options: UploadOptions): Promise<unknown> {
  const token = await (options.getToken ?? defaultToken)();
  const form = new FormData();
  form.append("file", file);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${config.apiUrl}/api/v1/datasets`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.setRequestHeader("X-Workspace-ID", options.workspaceId);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && event.total > 0) options.onProgress?.(event.loaded / event.total);
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        options.onProgress?.(1);
        try {
          resolve(xhr.responseText ? (JSON.parse(xhr.responseText) as unknown) : undefined);
        } catch {
          resolve(undefined);
        }
        return;
      }
      const response = new Response(xhr.responseText || null, {
        status: xhr.status >= 200 && xhr.status <= 599 ? xhr.status : 500,
        statusText: xhr.statusText,
      });
      void toApiError(response).then(reject);
    };
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Upload failed: network error."));
    xhr.onabort = () => reject(new DOMException("Upload cancelled.", "AbortError"));
    options.signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(form);
  });
}
