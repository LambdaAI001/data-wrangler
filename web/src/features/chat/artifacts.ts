import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { ApiError, apiFetch } from "@/api/client";
import { isVegaLiteContentType } from "@/lib/vega";

export type LoadedArtifact =
  | { kind: "image"; contentType: string; blob: Blob }
  | { kind: "vegalite"; contentType: string; spec: Record<string, unknown> }
  | { kind: "other"; contentType: string; blob: Blob };

export function artifactKind(contentType: string | null | undefined): LoadedArtifact["kind"] {
  if (isVegaLiteContentType(contentType)) return "vegalite";
  const base = (contentType ?? "").split(";")[0]?.trim().toLowerCase() ?? "";
  return base === "image/png" || base === "image/jpeg" || base === "image/webp" ? "image" : "other";
}

/**
 * Fetch an artifact with the bearer token (an <img src> cannot send one) and decide how to
 * render it from the Content-Type header. Artifacts never change, so the result is cached.
 */
export async function loadArtifact(id: string): Promise<LoadedArtifact> {
  const response = await apiFetch(`/api/v1/artifacts/${id}`);
  const contentType = response.headers.get("Content-Type") ?? "application/octet-stream";
  const kind = artifactKind(contentType);
  if (kind === "vegalite") {
    const spec: unknown = JSON.parse(await response.text());
    if (typeof spec !== "object" || spec === null || Array.isArray(spec)) {
      throw new Error("The chart spec is not a JSON object.");
    }
    return { kind, contentType, spec: spec as Record<string, unknown> };
  }
  return { kind, contentType, blob: await response.blob() };
}

export function useArtifact(id: string) {
  return useQuery({
    queryKey: ["artifact", id],
    queryFn: () => loadArtifact(id),
    staleTime: Infinity,
    gcTime: 10 * 60_000,
    // Retry once for network trouble, never for a 4xx (missing or forbidden artifact).
    retry: (count, error) => count < 1 && !(error instanceof ApiError && error.status < 500),
  });
}

/** An object URL for a blob, revoked when the blob changes or the component unmounts. */
export function useObjectUrl(blob: Blob | null | undefined): string | null {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!blob) {
      setUrl(null);
      return;
    }
    const objectUrl = URL.createObjectURL(blob);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [blob]);
  return url;
}

export function triggerDownload(url: string, filename: string): void {
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
}

export function chartFilename(id: string, extension: string): string {
  return `bella-chart-${id.slice(0, 8)}.${extension}`;
}
