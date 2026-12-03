/** The "Protected personal data" step: what was masked, and what the AI saw instead. */
import { ChevronRightIcon, EyeIcon, EyeOffIcon, ShieldCheckIcon } from "lucide-react";
import { useState } from "react";

import type { PrivacySummary } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

import { MaskedValuesTable } from "./MaskedValuesTable";
import { HighlightedPlaceholders } from "./ModelView";
import { entityLabel, usePrivacyPolicy, valuesLabel } from "./policy";
import { usePrivacyValues } from "./PrivacyContext";

const chipClass =
  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring";

export function PrivacyStep({ summary }: { summary: PrivacySummary }) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState<string | null>(null);
  const policy = usePrivacyPolicy();
  const shared = usePrivacyValues();
  const values = shared?.values ?? [];
  const shown = filter ? values.filter((v) => v.entity === filter) : values;
  const counts = Object.entries(summary.counts).sort(([, a], [, b]) => b - a);
  const detail = summary.total > 0 ? `${valuesLabel(summary.total)} masked` : "none found";
  const question = summary.question_seen;

  return (
    <Collapsible open={open} onOpenChange={setOpen} asChild>
      <div className="relative flex gap-3 pb-3 last:pb-0">
        <span aria-hidden="true" className="absolute top-7 bottom-0 left-3 w-px bg-border group-last/steps:hidden" />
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
          <CollapsibleContent className="mt-2 space-y-3 text-sm data-open:animate-in data-open:fade-in-0">
            {counts.length > 0 ? (
              <div className="flex flex-wrap gap-1.5" role="group" aria-label="Masked values by type">
                {values.length > 0 && (
                  <button
                    type="button"
                    aria-pressed={filter === null}
                    onClick={() => setFilter(null)}
                    className={cn(chipClass, filter === null ? "border-emerald-600/40 bg-emerald-50 dark:bg-emerald-400/15" : "hover:bg-muted")}
                  >
                    All <span className="font-semibold tabular-nums">{summary.total}</span>
                  </button>
                )}
                {counts.map(([type, count]) => (
                  <button
                    key={type}
                    type="button"
                    disabled={values.length === 0}
                    aria-pressed={filter === type}
                    onClick={() => setFilter(filter === type ? null : type)}
                    className={cn(
                      chipClass,
                      "border-emerald-600/20 text-emerald-900 disabled:cursor-default dark:border-emerald-400/20 dark:text-emerald-200",
                      filter === type ? "bg-emerald-100 dark:bg-emerald-400/20" : "bg-emerald-50/60 enabled:hover:bg-emerald-50 dark:bg-emerald-400/10",
                    )}
                  >
                    {entityLabel(policy.data, type)}
                    <span className="font-semibold tabular-nums">{count}</span>
                  </button>
                ))}
              </div>
            ) : (
              <p className="text-muted-foreground">No personal data was found in what Bella sent.</p>
            )}

            {values.length > 0 && (
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-xs text-muted-foreground">
                    {shared?.revealed
                      ? "Showing the full values."
                      : "Values are partly hidden. Revealing them is recorded in the audit log."}
                  </p>
                  {shared?.revealed ? (
                    <Button type="button" variant="outline" size="xs" onClick={shared.hide}>
                      <EyeOffIcon /> Hide values
                    </Button>
                  ) : (
                    shared?.reveal && (
                      <Button type="button" variant="outline" size="xs" onClick={shared.reveal} disabled={shared.revealing}>
                        <EyeIcon /> {shared.revealing ? "Revealing…" : "Reveal values"}
                      </Button>
                    )
                  )}
                </div>
                <MaskedValuesTable values={shown} policy={policy.data} />
                {summary.truncated && (
                  <p className="text-xs text-muted-foreground">More values were masked than are listed here.</p>
                )}
              </div>
            )}

            {question && question.includes("<") && (
              <div className="space-y-1">
                <p className="text-xs font-medium text-muted-foreground">Your question, as the AI received it</p>
                <p className="rounded-md border bg-muted/30 px-2.5 py-1.5 text-xs">
                  <HighlightedPlaceholders text={question} />
                </p>
              </div>
            )}

            <p className="text-xs leading-relaxed text-muted-foreground">
              Before anything left Britam&apos;s servers, Presidio replaced personal data with placeholders. The AI
              model never saw the real values; Bella restored them for you. Hover a placeholder in a step&apos;s{" "}
              <span className="font-medium">What the AI saw</span> view to see what it stands for.
            </p>
          </CollapsibleContent>
        </div>
      </div>
    </Collapsible>
  );
}
