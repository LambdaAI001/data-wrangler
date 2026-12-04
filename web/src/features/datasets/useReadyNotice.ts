import { useEffect, useRef } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";

import type { Dataset, DatasetStatus } from "@/api/types";

import { askAboutHref } from "./DatasetCard";

const WORKING: readonly DatasetStatus[] = ["uploaded", "processing"];

/**
 * Tell the user when a dataset they are watching finishes profiling, with a one-click way to
 * ask about it. Only status changes seen on this page are announced, not datasets that were
 * already ready when it opened.
 */
export function useReadyNotice(items: readonly Dataset[] | undefined) {
  const navigate = useNavigate();
  const seen = useRef(new Map<string, DatasetStatus>());

  useEffect(() => {
    if (!items) return;
    for (const d of items) {
      const before = seen.current.get(d.id);
      seen.current.set(d.id, d.status);
      if (!before || !WORKING.includes(before) || WORKING.includes(d.status)) continue;
      if (d.status === "ready") {
        toast.success(`${d.name} is ready`, {
          description: "Bella has profiled it and can answer questions about it.",
          action: { label: "Ask about it", onClick: () => void navigate(askAboutHref(d.id)) },
        });
      } else if (d.status === "failed") {
        toast.error(`${d.name} could not be read`, { description: d.error_message ?? undefined });
      }
    }
  }, [items, navigate]);
}
