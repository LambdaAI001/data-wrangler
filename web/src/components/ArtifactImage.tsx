import { useEffect, useState } from "react";

import { apiFetch } from "../api/client";
import { ui } from "../ui";

/** A chart: fetched with the bearer token (an <img src> cannot send one), shown as a blob. */
export function ArtifactImage({ artifactId }: { artifactId: string }) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let objectUrl: string | null = null;
    let cancelled = false;
    apiFetch(`/api/v1/artifacts/${artifactId}`)
      .then((response) => response.blob())
      .then((blob) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [artifactId]);

  if (failed) return <p className={ui.muted}>Chart unavailable.</p>;
  if (!url) return <div className="my-2 flex h-48 items-center justify-center rounded-lg bg-stone-200 text-stone-500 dark:bg-stone-800">Loading chart…</div>;
  return <img className="my-2 block max-w-full rounded-lg" src={url} alt="Chart produced by the analysis" />;
}
