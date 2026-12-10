import {
  ChartColumnIcon,
  CheckIcon,
  ChevronRightIcon,
  DatabaseIcon,
  LoaderCircleIcon,
  MessageSquareTextIcon,
  PanelRightOpenIcon,
  SearchIcon,
  TableIcon,
  TerminalIcon,
  XIcon,
  type LucideIcon,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { lazy, Suspense, useState } from "react";

import {
  ChainOfThought,
  ChainOfThoughtContent,
  ChainOfThoughtHeader,
} from "@/components/ai-elements/chain-of-thought";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Skeleton } from "@/components/ui/skeleton";
import type { PrivacySummary, ReviewInfo } from "@/api/types";
import { ModelViewSwitch } from "@/features/privacy/ModelView";
import { PrivacyStep } from "@/features/privacy/PrivacyStep";
import { cn } from "@/lib/utils";

import { PlanRow, ReviewRow } from "./AnalysisSteps";

import {
  codeOf,
  describeStep,
  savedTablesOf,
  stepMadeChart,
  timelineSummary,
  type ArtifactRef,
  type Step,
  type TimelineEntry,
} from "./turn";
import type { PanelTab } from "./panel";

const CodeView = lazy(() => import("./CodeView"));

export function CodeFallback() {
  return <Skeleton className="h-24 w-full rounded-md" aria-label="Loading code" />;
}

function stepIcon(step: Step, madeChart: boolean, savedTable: boolean): LucideIcon {
  if (step.tool === "list_datasets") return DatabaseIcon;
  if (step.tool === "describe_dataset") return SearchIcon;
  if (madeChart) return ChartColumnIcon;
  if (savedTable) return TableIcon;
  return TerminalIcon;
}

function StatusMark({ status }: { status: Step["status"] }) {
  if (status === "running") {
    return (
      <LoaderCircleIcon
        className="size-3.5 text-brand motion-safe:animate-spin"
        aria-label="Running"
      />
    );
  }
  if (status === "failed") return <XIcon className="size-3.5 text-destructive" aria-label="Failed" />;
  return <CheckIcon className="size-3.5 text-emerald-600 dark:text-emerald-400" aria-label="Done" />;
}

/** Program output, monospaced and scrollable. */
export function OutputBlock({ output, failed }: { output: string; failed?: boolean }) {
  if (!output.trim()) return <p className="text-xs text-muted-foreground">No output.</p>;
  return (
    <pre
      className={cn(
        "max-h-72 overflow-auto rounded-md border px-3 py-2 font-mono text-xs whitespace-pre-wrap break-words",
        failed ? "border-destructive/30 bg-destructive/5 text-destructive" : "bg-muted/40",
      )}
    >
      {output}
    </pre>
  );
}

interface StepRowProps {
  step: Step;
  artifacts: readonly ArtifactRef[];
  onOpen?: (callId: string, tab: PanelTab) => void;
}

function StepRow({ step, artifacts, onOpen }: StepRowProps) {
  const [open, setOpen] = useState(false);
  const madeChart = stepMadeChart(step, artifacts);
  const savedTables = savedTablesOf(step);
  const { title, detail } = describeStep(step, madeChart, savedTables);
  const Icon = stepIcon(step, madeChart, savedTables.length > 0);
  const code = codeOf(step);
  const expandable = Boolean(code || step.output);

  return (
    <Collapsible open={open} onOpenChange={setOpen} asChild>
      <div className="relative flex gap-3 pb-3 last:pb-0">
        <span
          aria-hidden="true"
          className="absolute top-7 bottom-0 left-3 w-px bg-border group-last/steps:hidden"
        />
        <span
          className={cn(
            "relative z-10 flex size-6 shrink-0 items-center justify-center rounded-full border bg-background",
            step.status === "running" && "border-brand/40 bg-brand/5",
            step.status === "failed" && "border-destructive/40",
          )}
        >
          <Icon className="size-3.5 text-muted-foreground" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex min-h-6 items-center gap-2">
            <CollapsibleTrigger
              disabled={!expandable}
              className="group/trigger flex min-w-0 items-center gap-1.5 rounded-sm text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default"
            >
              <span
                className={cn(
                  "truncate",
                  step.status === "running" ? "text-foreground" : "text-muted-foreground",
                )}
              >
                {title}
              </span>
              {detail && <span className="shrink-0 text-xs text-muted-foreground/80">({detail})</span>}
              <StatusMark status={step.status} />
              {expandable && (
                <ChevronRightIcon
                  aria-hidden="true"
                  className="size-3.5 shrink-0 text-muted-foreground transition-transform group-data-[state=open]/trigger:rotate-90"
                />
              )}
            </CollapsibleTrigger>
            {code && onOpen && (
              <Button
                type="button"
                variant="ghost"
                size="icon-xs"
                className="ml-auto text-muted-foreground"
                aria-label={`Open "${title}" in the results panel`}
                onClick={() => onOpen(step.callId, "code")}
              >
                <PanelRightOpenIcon />
              </Button>
            )}
          </div>
          <CollapsibleContent className="mt-2 space-y-2 data-open:animate-in data-open:fade-in-0 data-closed:animate-out data-closed:fade-out-0">
            {open && code && (
              <Suspense fallback={<CodeFallback />}>
                <CodeView code={code} />
              </Suspense>
            )}
            {open && step.output !== undefined && (
              <ModelViewSwitch modelOutput={step.modelOutput}>
                <OutputBlock output={step.output} failed={step.status === "failed"} />
              </ModelViewSwitch>
            )}
          </CollapsibleContent>
        </div>
      </div>
    </Collapsible>
  );
}

function NoteRow({ text }: { text: string }) {
  return (
    <div className="relative flex gap-3 pb-3 last:pb-0">
      <span
        aria-hidden="true"
        className="absolute top-7 bottom-0 left-3 w-px bg-border group-last/steps:hidden"
      />
      <span className="relative z-10 flex size-6 shrink-0 items-center justify-center rounded-full border bg-background">
        <MessageSquareTextIcon className="size-3.5 text-muted-foreground" aria-hidden="true" />
      </span>
      <p className="line-clamp-3 min-w-0 flex-1 pt-0.5 text-sm text-muted-foreground italic">{text}</p>
    </div>
  );
}

export interface StepTimelineProps {
  entries: readonly TimelineEntry[];
  artifacts: readonly ArtifactRef[];
  live: boolean;
  elapsedMs?: number;
  onOpen?: (callId: string, tab: PanelTab) => void;
  /** Personal data masked for this answer; shown as the first step. */
  privacy?: PrivacySummary | null;
  /** Deep analysis: the plan (first) and the self-review (last). */
  plan?: readonly string[];
  review?: ReviewInfo | null;
}

/** The agent's work for one answer: a live plan while running, a collapsed summary after. */
export function StepTimeline(props: StepTimelineProps) {
  const { entries, artifacts, live, elapsedMs, onOpen, privacy, plan = [], review = null } = props;
  const [open, setOpen] = useState(live);
  const steps = entries.filter((e): e is Step => e.kind === "step");
  if (entries.length === 0 && plan.length === 0) return null;

  return (
    <ChainOfThought open={open} onOpenChange={setOpen} className="space-y-0">
      <ChainOfThoughtHeader className="w-fit rounded-sm focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none">
        {timelineSummary(steps, live, elapsedMs)}
      </ChainOfThoughtHeader>
      <ChainOfThoughtContent className="mt-3 rounded-xl border bg-muted/20 p-3">
        <ol className="m-0 list-none p-0" aria-label="Steps">
          {plan.length > 0 && (
            <li className="group/steps">
              <PlanRow steps={plan} />
            </li>
          )}
          {privacy && (
            <li className="group/steps">
              <PrivacyStep summary={privacy} />
            </li>
          )}
          <AnimatePresence initial={false}>
            {entries.map((entry) => (
              <motion.li
                key={entry.kind === "step" ? entry.callId : entry.id}
                className="group/steps"
                initial={{ opacity: 0, y: -4 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.18, ease: "easeOut" }}
              >
                {entry.kind === "step" ? (
                  <StepRow step={entry} artifacts={artifacts} onOpen={onOpen} />
                ) : (
                  <NoteRow text={entry.text} />
                )}
              </motion.li>
            ))}
          </AnimatePresence>
          {review && (
            <li className="group/steps">
              <ReviewRow review={review} />
            </li>
          )}
        </ol>
      </ChainOfThoughtContent>
    </ChainOfThought>
  );
}
