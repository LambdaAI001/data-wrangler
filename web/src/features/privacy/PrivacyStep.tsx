/** The "Protected personal data" step at the top of an answer's step timeline. */
import { ChevronRightIcon, ShieldCheckIcon } from "lucide-react";
import { useState } from "react";

import type { PrivacySummary } from "@/api/types";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";

import { entityLabel, usePrivacyPolicy, valuesLabel } from "./policy";

export function PrivacyStep({ summary }: { summary: PrivacySummary }) {
  const [open, setOpen] = useState(false);
  const policy = usePrivacyPolicy();
  const entries = Object.entries(summary.counts).sort(([, a], [, b]) => b - a);
  const detail = summary.total > 0 ? `${valuesLabel(summary.total)} masked` : "none found";

  return (
    <Collapsible open={open} onOpenChange={setOpen} asChild>
      <div className="relative flex gap-3 pb-3 last:pb-0">
        <span
          aria-hidden="true"
          className="absolute top-7 bottom-0 left-3 w-px bg-border group-last/steps:hidden"
        />
        <span className="relative z-10 flex size-6 shrink-0 items-center justify-center rounded-full border border-emerald-600/30 bg-emerald-50 dark:border-emerald-400/30 dark:bg-emerald-400/10">
          <ShieldCheckIcon className="size-3.5 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <CollapsibleTrigger className="group/trigger flex min-h-6 min-w-0 items-center gap-1.5 rounded-sm text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <span className="truncate text-muted-foreground">Protected personal data</span>
            <span className="shrink-0 text-xs text-muted-foreground/80">({detail})</span>
            <ChevronRightIcon
              aria-hidden="true"
              className="size-3.5 shrink-0 text-muted-foreground transition-transform group-data-[state=open]/trigger:rotate-90"
            />
          </CollapsibleTrigger>
          <CollapsibleContent className="mt-2 space-y-2 text-sm data-open:animate-in data-open:fade-in-0">
            {entries.length > 0 ? (
              <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label="Masked values by type">
                {entries.map(([type, count]) => (
                  <li
                    key={type}
                    className="inline-flex items-center gap-1.5 rounded-full border border-emerald-600/20 bg-emerald-50/60 px-2.5 py-0.5 text-xs text-emerald-900 dark:border-emerald-400/20 dark:bg-emerald-400/10 dark:text-emerald-200"
                  >
                    {entityLabel(policy.data, type)}
                    <span className="font-semibold tabular-nums">{count}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-muted-foreground">No personal data was found in what Bella sent.</p>
            )}
            <p className="text-xs leading-relaxed text-muted-foreground">
              Before anything left Britam&apos;s servers, Presidio replaced personal data with
              placeholders such as{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-[0.7rem]">&lt;PERSON_1&gt;</code>.
              The AI model never saw the real values; Bella restored them for you. Open a step&apos;s
              output and choose <span className="font-medium">What the AI saw</span> to compare.
            </p>
          </CollapsibleContent>
        </div>
      </div>
    </Collapsible>
  );
}
