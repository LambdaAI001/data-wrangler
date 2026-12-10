/** Messages in a conversation: the user's question and Bella's answer. */
import { AlertTriangleIcon, AtSignIcon, RotateCcwIcon, SquareIcon } from "lucide-react";

import type { Message as ApiMessage, Feedback, PrivacySummary, ReviewInfo } from "@/api/types";
import { Message, MessageContent, MessageResponse } from "@/components/ai-elements/message";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PrivacyProvider } from "@/features/privacy/PrivacyContext";
import { cn } from "@/lib/utils";

import { RelatedQuestions, SourcesRow, type SourceDataset } from "./AnswerExtras";
import { AnswerFooter, type AnswerMeta } from "./AnswerFooter";
import { ArtifactViewer } from "./ArtifactViewer";
import { useDatasetCode } from "./DatasetPeek";
import { BellaAvatar } from "./Mascot";
import { splitQuestion } from "./mentions";
import { useOpenPanel, type PanelTab } from "./panel";
import { StepTimeline } from "./StepTimeline";
import {
  datasetsUsed,
  isVerifiedMessage,
  stepsFromMessage,
  STOPPED_MESSAGE,
  type ArtifactRef,
  type Step,
  type TimelineEntry,
} from "./turn";

export { ExportMenuItems, formatMeta, type AnswerMeta } from "./AnswerFooter";

export function UserMessage({ content }: { content: string }) {
  const { datasets, text } = splitQuestion(content);
  return (
    <Message from="user" className="max-w-[min(85%,42rem)]">
      {datasets.length > 0 && (
        <ul className="m-0 flex list-none flex-wrap justify-end gap-1 p-0" aria-label="Datasets mentioned">
          {datasets.map((name) => (
            <li key={name}>
              <Badge variant="outline" className="gap-1 rounded-md bg-background font-normal text-muted-foreground">
                <AtSignIcon aria-hidden="true" />
                {name}
              </Badge>
            </li>
          ))}
        </ul>
      )}
      <MessageContent className="rounded-2xl bg-primary/8 whitespace-pre-wrap group-[.is-user]:bg-primary/8 dark:group-[.is-user]:bg-primary/15">
        {text}
      </MessageContent>
    </Message>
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
  /** Replies offered for a clarifying question (shown instead of follow-ups). */
  options?: readonly string[];
  onAsk?: (question: string) => void;
  /** Datasets the answer's code used. */
  sources?: readonly SourceDataset[];
  /** Personal data masked before the AI model saw it. */
  privacy?: PrivacySummary | null;
  /** Deep analysis: the plan followed and the self-review. */
  plan?: readonly string[];
  review?: ReviewInfo | null;
}

function ErrorNotice({ error, onRetry }: { error: string; onRetry?: () => void }) {
  if (error === STOPPED_MESSAGE) {
    // The user's own choice, not a failure: neutral, with a way to ask again.
    return (
      <div className="flex items-center gap-2 rounded-xl border bg-muted/40 px-3 py-2.5 text-sm text-muted-foreground">
        <SquareIcon className="size-3.5 shrink-0 fill-current" aria-hidden="true" />
        <span className="flex-1">{error}</span>
        {onRetry && (
          <Button type="button" variant="outline" size="xs" className="shrink-0 bg-background" onClick={onRetry}>
            <RotateCcwIcon /> Ask again
          </Button>
        )}
      </div>
    );
  }
  return (
    <div
      role="alert"
      className="flex items-start gap-2 rounded-xl border border-destructive/30 bg-destructive/5 px-3 py-2.5 text-sm text-destructive"
    >
      <AlertTriangleIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <span className="flex-1">{error}</span>
      {onRetry && (
        <Button type="button" variant="outline" size="xs" className="shrink-0 bg-background" onClick={onRetry}>
          <RotateCcwIcon /> Try again
        </Button>
      )}
    </div>
  );
}

/** One answer from Bella: step timeline, sources, the answer, its charts and a footer. */
export function AssistantTurn(props: AssistantTurnProps) {
  const { panelKey, conversationId, entries, artifacts, content, error = null, placeholder } = props;
  const { streaming = false, live = false, verified = false, onRewrite, onAsk } = props;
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
  const answered = !live && !streaming && !error && Boolean(content);
  const components = useDatasetCode(props.sources ?? []);

  return (
    <PrivacyProvider summary={props.privacy} conversationId={conversationId} messageId={props.messageId ?? null}>
      <Message from="assistant" className="max-w-full flex-row items-start gap-3">
        <BellaAvatar className="mt-0.5" working={live} />
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <span className="sr-only">Bella said:</span>
          <StepTimeline
            entries={entries}
            artifacts={artifacts}
            live={live}
            elapsedMs={props.elapsedMs}
            onOpen={(callId, tab) => open(tab, { callId })}
            privacy={props.privacy}
            plan={props.plan}
            review={props.review}
          />
          <SourcesRow datasets={props.sources ?? []} />
          {error ? (
            <ErrorNotice error={error} onRetry={onRewrite} />
          ) : content ? (
            <MessageContent className="w-full text-[0.95rem] leading-relaxed">
              <div aria-hidden={streaming || undefined} aria-busy={streaming || undefined}>
                <MessageResponse
                  isAnimating={streaming}
                  parseIncompleteMarkdown={streaming}
                  components={components}
                >
                  {content}
                </MessageResponse>
              </div>
            </MessageContent>
          ) : null}
          {artifacts.length > 0 && (
            <div className={cn("grid gap-3", artifacts.length > 1 && "sm:grid-cols-2")}>
              {artifacts.map((a) => (
                <ArtifactViewer key={a.id} artifactId={a.id} />
              ))}
            </div>
          )}
          {/* The thinking indicator goes last, below any charts already made. */}
          {!error && !content && placeholder}
          {answered && (
            <AnswerFooter
              conversationId={conversationId}
              content={content}
              verified={verified}
              usedData={steps.length > 0}
              asking={(props.options?.length ?? 0) > 0}
              onOpenCode={verified && steps.length > 0 ? () => open("code") : undefined}
              privacy={props.privacy ?? null}
              deep={(props.plan?.length ?? 0) > 0 || Boolean(props.review)}
              messageId={props.messageId ?? null}
              feedback={props.feedback ?? null}
              meta={props.meta ?? null}
              onRewrite={onRewrite}
            />
          )}
          {answered &&
            onAsk &&
            ((props.options?.length ?? 0) > 0 ? (
              <RelatedQuestions title="Choose one" label="Replies" questions={props.options ?? []} onAsk={onAsk} />
            ) : (
              <RelatedQuestions questions={props.followUps ?? []} onAsk={onAsk} />
            ))}
        </div>
      </Message>
    </PrivacyProvider>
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
  return (
    <AssistantTurn
      panelKey={message.id}
      conversationId={conversationId}
      entries={entries}
      artifacts={message.artifact_ids.map((id) => ({ id, callId: null }))}
      content={message.content}
      elapsedMs={message.latency_ms ?? undefined}
      verified={isVerifiedMessage(message)}
      error={message.error_message}
      onRewrite={onRewrite}
      messageId={message.id}
      feedback={message.feedback ?? null}
      followUps={message.follow_ups ?? []}
      options={message.clarification?.options ?? []}
      onAsk={onAsk}
      sources={datasetsUsed(entries, datasets)}
      privacy={message.privacy ?? null}
      plan={message.analysis?.plan ?? []}
      review={message.analysis?.review ?? null}
      meta={{
        model: message.model,
        promptTokens: message.prompt_tokens,
        completionTokens: message.completion_tokens,
        costUsd: message.cost_usd,
        latencyMs: message.latency_ms,
        includesFollowUps: (message.follow_ups?.length ?? 0) > 0,
      }}
    />
  );
}
