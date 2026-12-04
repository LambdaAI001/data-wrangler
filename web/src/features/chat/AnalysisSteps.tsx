/** Deep analysis in the step timeline: the plan Bella followed, and its self-review. */
import { ChevronRightIcon, ClipboardCheckIcon, ListChecksIcon, type LucideIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import type { ReviewInfo } from "@/api/types";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

function AnalysisRow({
  icon: Icon,
  title,
  detail,
  tone = "default",
  children,
}: {
  icon: LucideIcon;
  title: string;
  detail: string;
  tone?: "default" | "good" | "warn";
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Collapsible open={open} onOpenChange={setOpen} asChild>
      <div className="relative flex gap-3 pb-3 last:pb-0">
        <span aria-hidden="true" className="absolute top-7 bottom-0 left-3 w-px bg-border group-last/steps:hidden" />
        <span
          className={cn(
            "relative z-10 flex size-6 shrink-0 items-center justify-center rounded-full border bg-background",
            tone === "good" && "border-emerald-600/30 bg-emerald-50 dark:border-emerald-400/30 dark:bg-emerald-400/10",
            tone === "warn" && "border-amber-600/30 bg-amber-50 dark:border-amber-400/30 dark:bg-amber-400/10",
          )}
        >
          <Icon
            aria-hidden="true"
            className={cn(
              "size-3.5 text-muted-foreground",
              tone === "good" && "text-emerald-700 dark:text-emerald-400",
              tone === "warn" && "text-amber-700 dark:text-amber-400",
            )}
          />
        </span>
        <div className="min-w-0 flex-1">
          <CollapsibleTrigger className="group/trigger flex min-h-6 min-w-0 items-center gap-1.5 rounded-sm text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <span className="truncate text-muted-foreground">{title}</span>
            <span className="shrink-0 text-xs text-muted-foreground/80">({detail})</span>
            <ChevronRightIcon
              aria-hidden="true"
              className="size-3.5 shrink-0 text-muted-foreground transition-transform group-data-[state=open]/trigger:rotate-90"
            />
          </CollapsibleTrigger>
          <CollapsibleContent className="mt-2 text-sm data-open:animate-in data-open:fade-in-0">{children}</CollapsibleContent>
        </div>
      </div>
    </Collapsible>
  );
}

export function PlanRow({ steps }: { steps: readonly string[] }) {
  return (
    <AnalysisRow icon={ListChecksIcon} title="Analysis plan" detail={`${steps.length} steps`}>
      <ol className="m-0 list-decimal space-y-1 pl-5 text-muted-foreground" aria-label="Analysis plan">
        {steps.map((step, index) => (
          <li key={index}>{step}</li>
        ))}
      </ol>
    </AnalysisRow>
  );
}

export function ReviewRow({ review }: { review: ReviewInfo }) {
  const count = review.issues.length;
  const detail = count === 0 ? "no issues found" : `${count} issue${count === 1 ? "" : "s"} found${review.revised ? ", answer revised" : ""}`;
  return (
    <AnalysisRow icon={ClipboardCheckIcon} title="Self-review" detail={detail} tone={count === 0 ? "good" : "warn"}>
      {count === 0 ? (
        <p className="text-muted-foreground">
          Bella checked its numbers against the code output, the data issues, the method and the stated uncertainty, and
          found nothing to fix.
        </p>
      ) : (
        <div className="space-y-1.5">
          <ul className="m-0 list-disc space-y-1 pl-5 text-muted-foreground" aria-label="Review issues">
            {review.issues.map((issue, index) => (
              <li key={index}>{issue}</li>
            ))}
          </ul>
          {review.revised && <p className="text-xs text-muted-foreground">Bella fixed these before giving its answer.</p>}
        </div>
      )}
    </AnalysisRow>
  );
}
