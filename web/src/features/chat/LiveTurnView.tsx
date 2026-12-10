/** The answer being written right now, built from the turn's stream events. */
import { useEffect, useState } from "react";

import type { Dataset } from "@/api/types";

import { ThinkingIndicator } from "./Mascot";
import { AssistantTurn, UserMessage } from "./MessageViews";
import { datasetsUsed, describeStep, type LiveTurn, type Step } from "./turn";

/** What Bella is doing right now, for the thinking indicator. */
export function activityLabel(turn: LiveTurn): string {
  const running = [...turn.timeline]
    .reverse()
    .find((e): e is Step => e.kind === "step" && e.status === "running");
  if (running) return describeStep(running).title;
  if (turn.timeline.length === 0) return "Thinking";
  return "Working out the next step";
}

export function LiveTurnView({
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
        options={turn.answer?.clarification?.options ?? []}
        privacy={turn.privacy}
        plan={turn.plan}
        review={turn.review}
        sources={datasetsUsed(turn.timeline, datasets)}
      />
    </>
  );
}
