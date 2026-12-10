/** The row under a finished answer: trust badges on the left, actions on the right. */
import {
  BrainCircuitIcon,
  CheckIcon,
  CopyIcon,
  FileDownIcon,
  InfoIcon,
  MessageCircleIcon,
  RotateCcwIcon,
  ShieldCheckIcon,
  ShieldQuestionIcon,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { downloadFile } from "@/api/client";
import type { Feedback, PrivacySummary } from "@/api/types";
import { MessageAction, MessageActions } from "@/components/ai-elements/message";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { valuesLabel } from "@/features/privacy/policy";
import { cn } from "@/lib/utils";

import { FeedbackActions } from "./AnswerExtras";
import { formatDuration } from "./turn";

export interface AnswerMeta {
  model: string | null;
  promptTokens: number | null;
  completionTokens: number | null;
  costUsd: string | null;
  latencyMs: number | null;
  /** Tokens and cost include the follow-up suggestions call. */
  includesFollowUps?: boolean;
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
  if (meta.includesFollowUps) rows.push(["Includes", "Follow-up suggestions"]);
  return rows;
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
  const path = `/api/v1/conversations/${conversationId}/export${format === "docx" ? "?format=docx" : ""}`;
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

function ExportAction({ conversationId }: { conversationId: string }) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label="Export conversation"
          className="h-8 gap-1.5 px-2 font-normal"
        >
          <FileDownIcon />
          Export
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <ExportMenuItems conversationId={conversationId} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function DetailsAction({ meta }: { meta: AnswerMeta }) {
  const rows = metaRows(meta);
  if (rows.length === 0) return null;
  return (
    // A popover, not a tooltip: it opens on click, so it works on touch screens too.
    <Popover>
      <PopoverTrigger asChild>
        <Button type="button" variant="ghost" size="icon-sm" aria-label={`Answer details: ${formatMeta(meta)}`}>
          <InfoIcon />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-auto max-w-72 p-3">
        <p className="mb-1.5 text-xs font-medium">Answer details</p>
        <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
          {rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt className="text-muted-foreground">{label}</dt>
              <dd className="m-0 font-medium break-all">{value}</dd>
            </div>
          ))}
        </dl>
      </PopoverContent>
    </Popover>
  );
}

/** A reply that used no tool at all ("thanks", a reworded answer): nothing to verify. */
function NoDataBadge() {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          className="inline-flex h-6 items-center gap-1 rounded-full border px-2 text-xs text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <MessageCircleIcon className="size-3.5" aria-hidden="true" />
          No data used
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">
        Bella replied without looking at your data. Any figures in it were already worked out
        earlier in this chat.
      </TooltipContent>
    </Tooltip>
  );
}

function VerifiedBadge({ verified, onOpen }: { verified: boolean; onOpen?: () => void }) {
  const Icon = verified ? ShieldCheckIcon : ShieldQuestionIcon;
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
          {verified ? "Verified by code" : "Not verified"}
        </Button>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{hint}</TooltipContent>
    </Tooltip>
  );
}

/** "9 protected": personal data masked before the AI model saw anything. */
function PrivacyBadge({ privacy }: { privacy: PrivacySummary }) {
  const hint =
    privacy.total > 0
      ? `${valuesLabel(privacy.total)} of personal data were masked before reaching the AI model. Expand the steps to see details.`
      : "Checked for personal data before reaching the AI model: none was found.";
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          className="inline-flex h-6 items-center gap-1 rounded-full px-2 text-xs text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <ShieldCheckIcon className="size-3.5 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
          {privacy.total > 0 ? `${privacy.total} protected` : "Privacy checked"}
        </span>
      </TooltipTrigger>
      <TooltipContent className="max-w-64">{hint}</TooltipContent>
    </Tooltip>
  );
}

export interface AnswerFooterProps {
  conversationId: string;
  content: string;
  verified: boolean;
  /** False when the reply used no tool at all: shows "No data used" instead of "Not verified". */
  usedData?: boolean;
  /** A clarifying question, not an answer: nothing to verify, so no badge. */
  asking?: boolean;
  onOpenCode?: () => void;
  privacy: PrivacySummary | null;
  /** A deep analysis answer (shows a badge). */
  deep?: boolean;
  messageId: string | null;
  feedback: Feedback | null;
  meta: AnswerMeta | null;
  onRewrite?: () => void;
}

export function AnswerFooter(props: AnswerFooterProps) {
  const { conversationId, content, verified, onOpenCode, privacy, messageId, feedback, meta, onRewrite, deep } =
    props;
  const usedData = props.usedData ?? true;
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      {props.asking ? null : verified || usedData ? (
        <VerifiedBadge verified={verified} onOpen={onOpenCode} />
      ) : (
        <NoDataBadge />
      )}
      {deep && (
        <span className="inline-flex h-6 items-center gap-1 rounded-full bg-brand/10 px-2 text-xs font-medium text-brand">
          <BrainCircuitIcon className="size-3.5" aria-hidden="true" />
          Deep analysis
        </span>
      )}
      {privacy && <PrivacyBadge privacy={privacy} />}
      <MessageActions className="ml-auto gap-0.5 text-muted-foreground">
        {onRewrite && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onRewrite}
            title="Ask this question again"
            className="h-8 gap-1.5 px-2 font-normal"
          >
            <RotateCcwIcon aria-hidden="true" />
            Rewrite
          </Button>
        )}
        {messageId && <FeedbackActions conversationId={conversationId} messageId={messageId} initial={feedback} />}
        <CopyAction text={content} />
        <ExportAction conversationId={conversationId} />
        {meta && <DetailsAction meta={meta} />}
      </MessageActions>
    </div>
  );
}
