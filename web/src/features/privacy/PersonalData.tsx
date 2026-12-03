/** Dataset labels for personal-data columns (from the upload-time Presidio scan). */
import { ShieldCheckIcon } from "lucide-react";

import type { ProfileColumn } from "@/api/types";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

import { entityLabel, usePrivacyPolicy } from "./policy";

/** "Personal data · Names" on a column card. */
export function PersonalDataBadge({ type }: { type: string }) {
  const policy = usePrivacyPolicy();
  const label = entityLabel(policy.data, type);
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          className="inline-flex w-fit items-center gap-1 rounded-full border border-emerald-600/25 bg-emerald-50/70 px-2 py-0.5 text-[0.7rem] font-medium text-emerald-800 outline-none focus-visible:ring-2 focus-visible:ring-ring dark:border-emerald-400/25 dark:bg-emerald-400/10 dark:text-emerald-300"
        >
          <ShieldCheckIcon className="size-3" aria-hidden="true" />
          Personal data · {label}
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">
        Values in this column are masked before anything is sent to the AI model.
      </TooltipContent>
    </Tooltip>
  );
}

/** The notice above a dataset's columns when some hold personal data. */
export function PersonalDataNotice({ columns }: { columns: readonly ProfileColumn[] }) {
  const flagged = columns.filter((column) => column.pii);
  if (flagged.length === 0) return null;
  const names = flagged.map((column) => column.name);
  return (
    <p className="mb-3 flex items-start gap-2 rounded-xl border border-emerald-600/20 bg-emerald-50/50 px-3 py-2.5 text-sm dark:border-emerald-400/20 dark:bg-emerald-400/5">
      <ShieldCheckIcon className="mt-0.5 size-4 shrink-0 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
      <span>
        <span className="font-medium">
          {flagged.length === 1 ? "1 column holds" : `${flagged.length} columns hold`} personal data
        </span>{" "}
        <span className="text-muted-foreground">
          ({names.join(", ")}). Bella masks these values before anything is sent to the AI model.
        </span>
      </span>
    </p>
  );
}

/** Whether a dataset's profile flags any personal-data column. */
export function hasPersonalData(columns: readonly ProfileColumn[] | undefined): boolean {
  return Boolean(columns?.some((column) => column.pii));
}
