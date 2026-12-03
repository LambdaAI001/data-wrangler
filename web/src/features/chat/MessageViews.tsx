import {
  AlertTriangleIcon,
  CheckIcon,
  CopyIcon,
  FileDownIcon,
  InfoIcon,
  RotateCcwIcon,
  ShieldCheckIcon,
  ShieldQuestionIcon,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { downloadFile } from "@/api/client";
import type { Message as ApiMessage, Feedback } from "@/api/types";
import {
  Message,
  MessageAction,
  MessageActions,
  MessageContent,
  MessageResponse,
} from "@/components/ai-elements/message";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { FeedbackActions, RelatedQuestions, SourcesRow, type SourceDataset } from "./AnswerExtras";
import { ArtifactViewer } from "./ArtifactViewer";
import { BellaAvatar } from "./Mascot";
import { useOpenPanel, type PanelTab } from "./panel";
import { StepTimeline } from "./StepTimeline";
import {
  datasetsUsed,
  formatDuration,
  isVerifiedMessage,
  stepsFromMessage,
  type ArtifactRef,
  type Step,
  type TimelineEntry,
} from "./turn";

export function UserMessage({ content }: { content: string }) {
  return (
    <Message from="user" className="max-w-[min(85%,42rem)]">
      <MessageContent className="rounded-2xl bg-primary/8 whitespace-pre-wrap group-[.is-user]:bg-primary/8 dark:group-[.is-user]:bg-primary/15">
        {content}
      </MessageContent>
    </Message>
  );
}

export interface AnswerMeta {
  model: string | null;
  promptTokens: number | null;
  completionTokens: number | null;
  costUsd: string | null;
  latencyMs: number | null;
}

/** Label/value rows for the answer details tooltip (unknown parts are left out). */
export function metaRows(meta: AnswerMeta): [string, string][] {
  const rows: [string, string][] = [];
  if (meta.latencyMs !== null) rows.push(["Time", formatDuration(meta.latencyMs)]);
  if (meta.promptTokens !== null || meta.completionTokens !== null) {
    const tokens = (meta.promptTokens ?? 0) + (meta.completionTokens ?? 0);
    rows.push(["Tokens", tokens.toLocaleString("en-US")]);
  }
  if (meta.costUsd !== null && !Number.isNaN(Number(meta.costUsd))) {
    rows.push(["Cost", `$${Number(meta.costUsd).toFixed(4)}`]);
  }
  if (meta.model) rows.push(["Model", meta.model]);
  return rows;
}

function DetailsAction({ meta }: { meta: AnswerMeta }) {
  const rows = metaRows(meta);
  if (rows.length === 0) return null;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button type="button" variant="ghost" size="icon-sm" aria-label={`Answer details: ${formatMeta(meta)}`}>
          <InfoIcon />
        </Button>
      </TooltipTrigger>
      <TooltipContent className="max-w-72">
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="opacity-70">{label}</dt>
              <dd className="m-0 font-medium break-all">{value}</dd>
            </div>
          ))}
        </dl>
      </TooltipContent>
    </Tooltip>
  );
}

/** "model · 1,234 tokens · $0.0021 · 4.2 s" (parts that are unknown are left out). */
export function formatMeta(meta: AnswerMeta): string {
  const parts: string[] = [];
  if (meta.model) parts.push(meta.model);
  if (meta.promptTokens !== null || meta.completionTokens !== null) {
    const tokens = (meta.promptTokens ?? 0) + (meta.completionTokens ?? 0);
    parts.push(`${tokens.toLocaleString("en-US")} tokens`);
  }
  if (meta.costUsd !== null && !Number.isNaN(Number(meta.costUsd))) {
    parts.push(`$${Number(meta.costUsd).toFixed(4)}`);
  }
  if (meta.latencyMs !== null) parts.push(formatDuration(meta.latencyMs));
  return parts.join(" · ");
}

function exportConversation(conversationId: string, format: "html" | "docx") {
  const path =
    format === "html"
      ? `/api/v1/conversations/${conversationId}/export`
      : `/api/v1/conversations/${conversationId}/export?format=docx`;
  toast.promise(downloadFile(path, format === "html" ? "report.html" : "report.docx"), {
    loading: format === "html" ? "Preparing the HTML report…" : "Preparing the Word report…",
    success: "Report downloaded",
    error: (error: unknown) => (error instanceof Error ? error.message : "Export failed"),
  });
}

export function ExportMenuItems({ conversationId }: { conversationId: string }) {
  return (
    <>
      <DropdownMenuItem onSelect={() => exportConversation(conversationId, "html")}>
        <FileDownIcon /> Export as HTML
      </DropdownMenuItem>
      <DropdownMenuItem onSelect={() => exportConversation(conversationId, "docx")}>
        <FileDownIcon /> Export as Word
      </DropdownMenuItem>
    </>
  );
}

function CopyAction({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      toast.success("Answer copied");
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error("Could not copy the answer");
    }
  }
  return (
    <MessageAction tooltip={copied ? "Copied" : "Copy answer"} onClick={() => void copy()}>
      {copied ? <CheckIcon /> : <CopyIcon />}
    </MessageAction>
  );
}

function VerifiedBadge({ verified, onOpen }: { verified: boolean; onOpen?: () => void }) {
  const Icon = verified ? ShieldCheckIcon : ShieldQuestionIcon;
  const label = verified ? "Verified by code" : "Not verified";
  const hint = verified
    ? "Numbers in this answer come from code that ran on your data. Click to see the code."
    : "No code ran for this answer, so its numbers are not checked.";
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="outline"
          size="xs"
          onClick={onOpen}
          disabled={!onOpen}
          className={cn(
            "rounded-full disabled:opacity-100",
            verified
              ? "border-emerald-600/30 text-emerald-700 hover:text-emerald-800 dark:border-emerald-400/30 dark:text-emerald-400"
              : "border-amber-600/30 text-amber-700 dark:border-amber-400/30 dark:text-amber-400",
          )}
        >
          <Icon aria-hidden="true" />
          {label}
        </Button>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{hint}</TooltipContent>
    </Tooltip>
  );
}

export interface AssistantTurnProps {
  panelKey: string;
  conversationId: string;
  entries: readonly TimelineEntry[];
  artifacts: readonly ArtifactRef[];
  content: string;
  /** True while the answer text is still streaming. */
  streaming?: boolean;
  /** True while the agent is still working (live timeline). */
  live?: boolean;
  elapsedMs?: number;
  verified?: boolean;
  meta?: AnswerMeta | null;
  error?: string | null;
  /** Shown instead of the answer while nothing has streamed yet. */
  placeholder?: React.ReactNode;
  /** Ask the same question again (shown on the latest answer only). */
  onRewrite?: () => void;
  /** The saved answer's id, for feedback (absent until the answer is saved). */
  messageId?: string | null;
  feedback?: Feedback | null;
  /** Suggested next questions (shown when `onAsk` is given: the latest answer). */
  followUps?: readonly string[];
  onAsk?: (question: string) => void;
  /** Datasets the answer's code used. */
  sources?: readonly SourceDataset[];
}

/** One answer from Bella: step timeline, the answer, its charts and a footer. */
export function AssistantTurn({
  panelKey,
  conversationId,
  entries,
  artifacts,
  content,
  streaming = false,
  live = false,
  elapsedMs,
  verified = false,
  meta = null,
  error = null,
  placeholder,
  onRewrite,
  messageId = null,
  feedback = null,
  followUps = [],
  onAsk,
  sources = [],
}: AssistantTurnProps) {
  const openPanel = useOpenPanel();
  const steps = entries.filter((e): e is Step => e.kind === "step");
  const open = (tab: PanelTab, focus: { callId?: string; artifactId?: string } = {}) =>
    openPanel({
      key: panelKey,
      steps,
      artifacts: [...artifacts],
      tab,
      focusCallId: focus.callId,
      focusArtifactId: focus.artifactId,
    });
  const finished = !live && !streaming;

  return (
    <Message from="assistant" className="max-w-full flex-row items-start gap-3">
      <BellaAvatar className="mt-0.5" />
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <span className="sr-only">Bella said:</span>
        <StepTimeline
          entries={entries}
          artifacts={artifacts}
          live={live}
          elapsedMs={elapsedMs}
          onOpen={(callId, tab) => open(tab, { callId })}
        />
        <SourcesRow datasets={sources} />
        {error ? (
          <div
            role="alert"
            className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-3 py-2.5 text-sm text-destructive"
          >
            <AlertTriangleIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span className="flex-1">{error}</span>
            {onRewrite && (
              <Button type="button" variant="outline" size="xs" className="shrink-0 bg-background" onClick={onRewrite}>
                <RotateCcwIcon /> Try again
              </Button>
            )}
          </div>
        ) : content ? (
          <MessageContent className="w-full text-[0.95rem] leading-relaxed">
            <div aria-hidden={streaming || undefined} aria-busy={streaming || undefined}>
              <MessageResponse isAnimating={streaming} parseIncompleteMarkdown={streaming}>
                {content}
              </MessageResponse>
            </div>
          </MessageContent>
        ) : null}
        {artifacts.length > 0 && (
          <div className={cn("grid gap-3", artifacts.length > 1 && "sm:grid-cols-2")}>
            {artifacts.map((a) => (
              <ArtifactViewer
                key={a.id}
                artifactId={a.id}
                onOpen={() => open("chart", { artifactId: a.id })}
              />
            ))}
          </div>
        )}
        {/* The thinking indicator goes last, below any charts already made. */}
        {!error && !content && placeholder}
        {finished && !error && content && (
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <VerifiedBadge
              verified={verified}
              onOpen={verified && steps.length > 0 ? () => open("code") : undefined}
            />
            <MessageActions className="ml-auto gap-0.5 text-muted-foreground">
              {onRewrite && (
                <MessageAction tooltip="Rewrite: ask this again" onClick={onRewrite}>
                  <RotateCcwIcon />
                </MessageAction>
              )}
              {messageId && (
                <FeedbackActions conversationId={conversationId} messageId={messageId} initial={feedback} />
              )}
              <CopyAction text={content} />
              <DropdownMenu>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <DropdownMenuTrigger asChild>
                      <Button type="button" variant="ghost" size="icon-sm" aria-label="Export conversation">
                        <FileDownIcon />
                      </Button>
                    </DropdownMenuTrigger>
                  </TooltipTrigger>
                  <TooltipContent>Export conversation</TooltipContent>
                </Tooltip>
                <DropdownMenuContent align="start">
                  <ExportMenuItems conversationId={conversationId} />
                </DropdownMenuContent>
              </DropdownMenu>
              {meta && <DetailsAction meta={meta} />}
            </MessageActions>
          </div>
        )}
        {finished && !error && content && onAsk && <RelatedQuestions questions={followUps} onAsk={onAsk} />}
      </div>
    </Message>
  );
}

/** A saved assistant message. */
export function SavedAssistantMessage({
  message,
  conversationId,
  onRewrite,
  onAsk,
  datasets = [],
}: {
  message: ApiMessage;
  conversationId: string;
  onRewrite?: () => void;
  /** Given for the latest answer: shows its related questions. */
  onAsk?: (question: string) => void;
  datasets?: readonly SourceDataset[];
}) {
  const entries = stepsFromMessage(message);
  const artifacts: ArtifactRef[] = message.artifact_ids.map((id) => ({ id, callId: null }));
  return (
    <AssistantTurn
      panelKey={message.id}
      conversationId={conversationId}
      entries={entries}
      artifacts={artifacts}
      content={message.content}
      elapsedMs={message.latency_ms ?? undefined}
      verified={isVerifiedMessage(message)}
      error={message.error_message}
      onRewrite={onRewrite}
      messageId={message.id}
      feedback={message.feedback ?? null}
      followUps={message.follow_ups ?? []}
      onAsk={onAsk}
      sources={datasetsUsed(entries, datasets)}
      meta={{
        model: message.model,
        promptTokens: message.prompt_tokens,
        completionTokens: message.completion_tokens,
        costUsd: message.cost_usd,
        latencyMs: message.latency_ms,
      }}
    />
  );
}
