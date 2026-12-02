import type { DatasetStatus } from "../../api/types";
import { cn } from "@/lib/utils";
import { statusMeta } from "./format";

export function StatusPill({ status, className }: { status: DatasetStatus; className?: string }) {
  const meta = statusMeta(status);
  return (
    <span
      className={cn(
        "inline-flex h-5 shrink-0 items-center gap-1.5 rounded-full px-2 text-[0.7rem] font-medium ring-1 ring-inset",
        meta.tone,
        className,
      )}
    >
      <span
        aria-hidden="true"
        className={cn("size-1.5 rounded-full", meta.dot, meta.busy && "animate-pulse")}
      />
      {meta.label}
    </span>
  );
}
