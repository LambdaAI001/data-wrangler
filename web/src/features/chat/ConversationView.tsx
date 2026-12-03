import { useQuery } from "@tanstack/react-query";
import { DatabaseIcon, EllipsisIcon, SquarePenIcon, Trash2Icon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { ApiError, api } from "@/api/client";
import type { ConversationDetail, Dataset, Message, Page } from "@/api/types";
import {
  Conversation,
  ConversationContent,
  ConversationScrollButton,
} from "@/components/ai-elements/conversation";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { useWorkspace } from "@/hooks";

import { Composer } from "./Composer";
import { conversationTitle } from "./conversation-groups";
import { DeleteConversationDialog } from "./DeleteConversationDialog";
import { RobotIllustration, ThinkingIndicator } from "./Mascot";
import { AssistantTurn, ExportMenuItems, SavedAssistantMessage, UserMessage } from "./MessageViews";
import { datasetsUsed, describeStep, type LiveTurn, type Step } from "./turn";
import { useTurn } from "./useTurn";

const AWAIT_POLL_MS = 3000;
const AWAIT_GIVE_UP_MS = 5 * 60_000;
/** Re-attach to a question saved this recently that has no answer yet (a reload mid-turn). */
const RESUME_WINDOW_MS = 30 * 60_000;

export function useReadyDatasets() {
  const { workspace } = useWorkspace();
  return useQuery({
    queryKey: ["datasets", workspace?.id],
    queryFn: () => api<Page<Dataset>>("/api/v1/datasets?limit=200"),
    select: (page) => page.items.filter((d) => d.status === "ready"),
  });
}

/** What Bella is doing right now, for the thinking indicator. */
export function activityLabel(turn: LiveTurn): string {
  const running = [...turn.timeline]
    .reverse()
    .find((e): e is Step => e.kind === "step" && e.status === "running");
  if (running) return describeStep(running).title;
  if (turn.timeline.length === 0) return "Thinking";
  return "Working out the next step";
}

function MessagesSkeleton() {
  return (
    <div className="mx-auto w-full max-w-3xl space-y-8 px-4 py-8" role="status" aria-label="Loading conversation">
      <Skeleton className="ml-auto h-10 w-2/5 rounded-2xl" />
      <div className="flex gap-3">
        <Skeleton className="size-9 shrink-0 rounded-full" />
        <div className="flex-1 space-y-2">
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-5/6" />
          <Skeleton className="h-40 w-full rounded-xl" />
        </div>
      </div>
    </div>
  );
}

function ScopeBadge({ datasetIds, datasets }: { datasetIds: string[]; datasets: Dataset[] | undefined }) {
  const names = datasetIds.map((id) => datasets?.find((d) => d.id === id)?.name ?? "a removed dataset");
  const label = datasetIds.length === 0 ? "All datasets" : `${datasetIds.length} dataset${datasetIds.length === 1 ? "" : "s"}`;
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Badge variant="outline" tabIndex={0} className="hidden gap-1 font-normal text-muted-foreground sm:inline-flex">
          <DatabaseIcon aria-hidden="true" />
          {label}
        </Badge>
      </TooltipTrigger>
      <TooltipContent className="max-w-72">
        {datasetIds.length === 0
          ? "Bella can use every ready dataset in this workspace."
          : `Limited to: ${names.join(", ")}`}
      </TooltipContent>
    </Tooltip>
  );
}

export interface ConversationViewProps {
  id: string;
  /** A question to send as soon as the view opens (from the new-chat screen). */
  initialQuestion?: string | null;
  onInitialQuestionSent?: () => void;
}

export function ConversationView({ id, initialQuestion, onInitialQuestionSent }: ConversationViewProps) {
  const navigate = useNavigate();
  const turn = useTurn(id);
  const { live, awaitingSince, stopAwaiting } = turn;
  const datasets = useReadyDatasets();
  const [deleting, setDeleting] = useState(false);
  const detail = useQuery({
    queryKey: ["conversation", id],
    queryFn: () => api<ConversationDetail>(`/api/v1/conversations/${id}`),
    refetchInterval: (query) => {
      if (awaitingSince === null || Date.now() - awaitingSince > AWAIT_POLL_MS + AWAIT_GIVE_UP_MS) return false;
      return query.state.data?.messages.at(-1)?.role === "user" ? AWAIT_POLL_MS : false;
    },
  });
  const messages = detail.data?.messages;
  const last = messages?.at(-1);
  const awaiting = awaitingSince !== null && !live && last?.role === "user";

  // The question from the new-chat screen: send it once.
  const sentInitial = useRef(false);
  const { send } = turn;
  useEffect(() => {
    if (!initialQuestion || sentInitial.current) return;
    sentInitial.current = true;
    onInitialQuestionSent?.();
    void send(initialQuestion);
  }, [initialQuestion, onInitialQuestionSent, send]);

  // Stop polling once the answer has arrived.
  useEffect(() => {
    if (awaitingSince !== null && last?.role === "assistant") stopAwaiting();
  }, [awaitingSince, last, stopAwaiting]);

  // Reloaded mid-turn: follow the answer that is still being written.
  const { resume } = turn;
  useEffect(() => {
    if (!last || last.role !== "user" || live || initialQuestion) return;
    if (Date.now() - Date.parse(last.created_at) > RESUME_WINDOW_MS) return;
    void resume(last.id, last.content);
  }, [last, live, resume, initialQuestion]);

  if (detail.isError) {
    const notFound = detail.error instanceof ApiError && detail.error.status === 404;
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 p-6 text-center">
        <RobotIllustration size={120} className="h-auto w-28" />
        <h2 className="text-lg font-semibold">
          {notFound ? "This conversation does not exist" : "Could not load this conversation"}
        </h2>
        <p className="max-w-sm text-sm text-muted-foreground">
          {notFound
            ? "It may have been deleted, or it belongs to another workspace."
            : detail.error instanceof Error
              ? detail.error.message
              : "Please try again."}
        </p>
        <div className="flex gap-2">
          {!notFound && (
            <Button type="button" variant="outline" onClick={() => void detail.refetch()}>
              Try again
            </Button>
          )}
          <Button asChild>
            <Link to="/chat">New chat</Link>
          </Button>
        </div>
      </div>
    );
  }

  const conversation = detail.data;
  // While a turn is live, saved messages from its question on are drawn by the live view.
  const cut = live?.userMessageId ? (messages?.findIndex((m) => m.id === live.userMessageId) ?? -1) : -1;
  const saved: Message[] = messages ? (cut >= 0 ? messages.slice(0, cut) : messages) : [];
  const mentionOptions = (datasets.data ?? []).filter(
    (d) => !conversation || conversation.dataset_ids.length === 0 || conversation.dataset_ids.includes(d.id),
  );
  const restricted = (conversation?.dataset_ids.length ?? 0) > 0;
  const busy = live !== null;
  const ask = (question: string) => void turn.send(question);
  /** Rewrite is offered on the latest answer only, and not while another answer is running. */
  const rewriteFor = (list: Message[], index: number): (() => void) | undefined => {
    if (busy || index !== list.length - 1) return undefined;
    const question = list.slice(0, index).findLast((m) => m.role === "user")?.content;
    return question ? () => void turn.send(question) : undefined;
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 border-b px-3 sm:px-4">
        <SidebarTrigger aria-label="Toggle navigation" className="-ml-1" />
        {conversation ? (
          <h1 className="min-w-0 flex-1 truncate text-sm font-semibold">{conversationTitle(conversation)}</h1>
        ) : (
          <div className="min-w-0 flex-1">
            <Skeleton className="h-4 w-48" />
          </div>
        )}
        {conversation && <ScopeBadge datasetIds={conversation.dataset_ids} datasets={datasets.data} />}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Conversation options" disabled={!conversation}>
              <EllipsisIcon />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => void navigate("/chat")}>
              <SquarePenIcon /> New chat
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <ExportMenuItems conversationId={id} />
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(true)}>
              <Trash2Icon /> Delete conversation
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </header>

      <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">
        {live ? `Bella: ${activityLabel(live)}` : turn.announcement}
      </div>

      {!conversation ? (
        <div className="min-h-0 flex-1 overflow-hidden">
          <MessagesSkeleton />
        </div>
      ) : (
        <Conversation className="min-h-0" aria-label="Messages" aria-live="off">
          <ConversationContent className="mx-auto w-full max-w-3xl gap-8 px-4 pt-6 pb-10">
            {saved.length === 0 && !live && (
              <div className="flex flex-col items-center gap-2 py-16 text-center text-sm text-muted-foreground">
                <RobotIllustration size={120} className="h-auto w-24" />
                Ask your first question below.
              </div>
            )}
            {saved.map((message, index) =>
              message.role === "user" ? (
                <UserMessage key={message.id} content={message.content} />
              ) : (
                <SavedAssistantMessage
                  key={message.id}
                  message={message}
                  conversationId={id}
                  onRewrite={rewriteFor(saved, index)}
                  onAsk={!busy && index === saved.length - 1 ? ask : undefined}
                  datasets={datasets.data ?? []}
                />
              ),
            )}
            {live && <LiveTurnView turn={live} conversationId={id} datasets={datasets.data ?? []} />}
            {awaiting && (
              <div className="pl-12">
                <ThinkingIndicator label="Bella is still writing this answer" />
              </div>
            )}
          </ConversationContent>
          <ConversationScrollButton aria-label="Jump to the latest message" className="bottom-3 shadow-md" />
        </Conversation>
      )}

      <div className="mx-auto w-full max-w-3xl shrink-0 px-3 pb-3 sm:px-4 sm:pb-4">
        <Composer
          onSend={(question) => void turn.send(question)}
          busy={busy}
          onStop={turn.stop}
          mentionOptions={mentionOptions}
          mentionUploads={!restricted}
          uploadNote={restricted ? "Ready. This chat is limited to its own datasets; start a new chat to use it." : undefined}
          restore={turn.restore}
          autoFocus
        />
        <p className="mt-1.5 text-center text-[0.7rem] text-muted-foreground">
          Bella shows the code behind every number. Check important figures before you rely on them.
        </p>
      </div>
      <DeleteConversationDialog
        conversation={deleting && conversation ? conversation : null}
        isActive
        onClose={() => setDeleting(false)}
      />
    </div>
  );
}

function LiveTurnView({
  turn,
  conversationId,
  datasets,
}: {
  turn: LiveTurn;
  conversationId: string;
  datasets: readonly Dataset[];
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (turn.done || turn.answer) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [turn.done, turn.answer]);
  const content = turn.answer?.content ?? turn.draft;
  const working = !turn.answer && !turn.error;

  return (
    <>
      <UserMessage content={turn.question} />
      <AssistantTurn
        panelKey="live"
        conversationId={conversationId}
        entries={turn.timeline}
        artifacts={turn.artifacts}
        content={content}
        streaming={working && turn.draft.length > 0}
        live={working}
        elapsedMs={turn.answer?.latencyMs ?? now - turn.startedAt}
        verified={turn.answer?.verified ?? false}
        error={turn.error}
        meta={
          turn.answer
            ? {
                model: turn.answer.model,
                promptTokens: turn.answer.promptTokens,
                completionTokens: turn.answer.completionTokens,
                costUsd: turn.answer.costUsd,
                latencyMs: turn.answer.latencyMs,
              }
            : null
        }
        placeholder={working ? <ThinkingIndicator label={activityLabel(turn)} /> : null}
        messageId={turn.answer?.messageId ?? null}
        followUps={turn.followUps}
        sources={datasetsUsed(turn.timeline, datasets)}
      />
    </>
  );
}
