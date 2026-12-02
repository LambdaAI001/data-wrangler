import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "@/api/client";
import type { Dataset } from "@/api/types";

export const ACCEPTED_EXTENSIONS = [".csv", ".xlsx", ".json", ".parquet"] as const;
export const ACCEPT_ATTRIBUTE = ACCEPTED_EXTENSIONS.join(",");

export function isAcceptedFile(name: string): boolean {
  const lower = name.toLowerCase();
  return ACCEPTED_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

export type UploadState = "uploading" | "processing" | "ready" | "failed";

export interface Upload {
  key: string;
  filename: string;
  state: UploadState;
  datasets: Dataset[];
  error: string | null;
}

interface UploadResponse {
  upload_group_id: string;
  datasets: Dataset[];
}

/** Overall state of an upload from its datasets (an Excel file can yield several). */
export function uploadState(datasets: readonly Dataset[]): UploadState {
  if (datasets.length === 0) return "processing";
  if (datasets.some((d) => d.status === "failed")) return "failed";
  return datasets.every((d) => d.status === "ready") ? "ready" : "processing";
}

const POLL_MS = 1500;

/**
 * Upload files as datasets (POST /api/v1/datasets) and follow their processing until each
 * is ready or failed. ``onReady`` is called once per dataset that becomes ready.
 */
export function useDatasetUploads(onReady?: (dataset: Dataset) => void) {
  const queryClient = useQueryClient();
  const [uploads, setUploads] = useState<Upload[]>([]);
  const onReadyRef = useRef(onReady);
  onReadyRef.current = onReady;
  const counter = useRef(0);

  const update = useCallback((key: string, change: (u: Upload) => Upload) => {
    setUploads((list) => list.map((u) => (u.key === key ? change(u) : u)));
  }, []);

  const upload = useCallback(
    async (file: File) => {
      counter.current += 1;
      const key = `upload-${counter.current}`;
      setUploads((list) => [
        ...list,
        { key, filename: file.name, state: "uploading", datasets: [], error: null },
      ]);
      try {
        const form = new FormData();
        form.append("file", file);
        const response = await api<UploadResponse>("/api/v1/datasets", { method: "POST", body: form });
        update(key, (u) => ({ ...u, datasets: response.datasets, state: uploadState(response.datasets) }));
        void queryClient.invalidateQueries({ queryKey: ["datasets"] });
        for (const d of response.datasets) if (d.status === "ready") onReadyRef.current?.(d);
      } catch (error) {
        update(key, (u) => ({
          ...u,
          state: "failed",
          error: error instanceof Error ? error.message : "Upload failed",
        }));
      }
    },
    [queryClient, update],
  );

  const pending = uploads
    .filter((u) => u.state === "processing")
    .flatMap((u) => u.datasets.filter((d) => d.status !== "ready" && d.status !== "failed"));
  const pendingKey = pending.map((d) => d.id).join(",");

  useEffect(() => {
    if (!pendingKey) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      void (async () => {
        const ids = pendingKey.split(",");
        const fresh = await Promise.all(
          ids.map((id) => api<Dataset>(`/api/v1/datasets/${id}`).catch(() => null)),
        );
        if (cancelled) return;
        const byId = new Map(fresh.filter((d): d is Dataset => d !== null).map((d) => [d.id, d]));
        const before = new Map(uploads.flatMap((u) => u.datasets).map((d) => [d.id, d.status]));
        const newlyReady = [...byId.values()].filter(
          (d) => d.status === "ready" && before.get(d.id) !== "ready",
        );
        setUploads((list) =>
          list.map((u) => {
            if (!u.datasets.some((d) => byId.has(d.id))) return u;
            const datasets = u.datasets.map((d) => byId.get(d.id) ?? d);
            const failed = datasets.find((d) => d.status === "failed");
            return {
              ...u,
              datasets,
              state: uploadState(datasets),
              error: failed ? (failed.error_message ?? "Processing failed") : null,
            };
          }),
        );
        if (byId.size > 0) void queryClient.invalidateQueries({ queryKey: ["datasets"] });
        // Defer so the state update above has been applied.
        window.setTimeout(() => newlyReady.forEach((d) => onReadyRef.current?.(d)), 0);
      })();
    }, POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
    // A new poll is scheduled whenever the uploads change (each poll updates them).
  }, [pendingKey, uploads, queryClient]);

  const dismiss = useCallback((key: string) => {
    setUploads((list) => list.filter((u) => u.key !== key));
  }, []);

  return { uploads, upload, dismiss };
}
