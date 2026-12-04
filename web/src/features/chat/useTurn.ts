import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { ApiError, apiFetch } from "@/api/client";
import { readEvents } from "@/api/sse";

import type { AnalysisMode } from "./analysis-mode";
import { applyEvent, newLiveTurn, type LiveTurn } from "./turn";

/** Plain text of markdown, for a screen-reader announcement. */
function plainText(markdown: string, max = 300): string {
  const text = markdown
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[#*_`>|[\]()-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong.";
}

/**
 * Runs a turn: posts the question and applies the streamed events to a live turn, or
 * re-attaches to a turn still running server-side (after a reload). Stopping only stops
 * reading; the answer still completes on the server, so the conversation is then polled.
 */
export function useTurn(conversationId: string) {
  const queryClient = useQueryClient();
  const [live, setLive] = useState<LiveTurn | null>(null);
  const [restore, setRestore] = useState<{ text: string; nonce: number } | null>(null);
  const [awaitingSince, setAwaitingSince] = useState<number | null>(null);
  const [announcement, setAnnouncement] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const runningRef = useRef(false);
  const mountedRef = useRef(true);
  /** User messages already followed (so a finished or stopped turn is not re-attached). */
  const followed = useRef(new Set<string>());

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
    };
  }, []);

  const run = useCallback(
    async (
      question: string,
      open: (signal: AbortSignal) => Promise<Response>,
      userMessageId: string | null,
    ) => {
      if (runningRef.current) return;
      runningRef.current = true;
      const controller = new AbortController();
      abortRef.current = controller;
      let turn: LiveTurn = { ...newLiveTurn(question, Date.now()), userMessageId };
      setLive(turn);
      setAwaitingSince(null);
      setAnnouncement("Bella is working on your question.");
      let connected = false;
      try {
        const response = await open(controller.signal);
        connected = true;
        await readEvents(
          response,
          (event) => {
            turn = applyEvent(turn, event);
            if (turn.userMessageId) followed.current.add(turn.userMessageId);
            setLive(turn);
            if (event.event === "message_start") {
              // The question is saved and a new conversation now has its title: show it in the
              // header and the list while the answer is still being written.
              void queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
              void queryClient.invalidateQueries({ queryKey: ["conversations"] });
            }
          },
          controller.signal,
        );
      } catch (error) {
        if (!controller.signal.aborted && mountedRef.current) {
          if (!connected && userMessageId === null) {
            // Nothing was saved: give the question back.
            setRestore({ text: question, nonce: Date.now() });
            toast.error("Could not send your question", { description: errorMessage(error) });
          } else if (!(error instanceof ApiError && error.status === 404)) {
            toast.error("Lost the connection to Bella", {
              description: "The answer is still being written. It will appear here when it is ready.",
            });
            setAwaitingSince(Date.now());
          } else {
            setAwaitingSince(Date.now());
          }
        }
      } finally {
        if (turn.userMessageId) followed.current.add(turn.userMessageId);
        const stopped = controller.signal.aborted;
        if (mountedRef.current) {
          if (stopped) {
            setAwaitingSince(Date.now());
            toast("Stopped watching this answer", {
              description: "Bella finishes it in the background; it will appear here when it is ready.",
            });
            setAnnouncement("Stopped. The answer will appear when it is ready.");
          } else if (turn.error) {
            toast.error("Bella could not answer", { description: turn.error });
            setAnnouncement(`Bella could not answer: ${turn.error}`);
          } else if (turn.answer) {
            setAnnouncement(`Bella answered: ${plainText(turn.answer.content)}`);
          } else if (connected && !turn.done) {
            setAwaitingSince(Date.now());
          }
        }
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] }),
          queryClient.invalidateQueries({ queryKey: ["conversations"] }),
        ]);
        abortRef.current = null;
        runningRef.current = false;
        if (mountedRef.current) setLive(null);
      }
    },
    [conversationId, queryClient],
  );

  const send = useCallback(
    (question: string, mode: AnalysisMode = "quick") =>
      run(
        question,
        (signal) =>
          apiFetch(`/api/v1/conversations/${conversationId}/messages`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ content: question, mode }),
            signal,
          }),
        null,
      ),
    [conversationId, run],
  );

  /** Follow a turn already running server-side (replays its events from the start). */
  const resume = useCallback(
    (userMessageId: string, question: string) => {
      if (followed.current.has(userMessageId)) return;
      followed.current.add(userMessageId);
      return run(
        question,
        (signal) =>
          apiFetch(`/api/v1/conversations/${conversationId}/messages/${userMessageId}/events`, {
            signal,
          }),
        userMessageId,
      );
    },
    [conversationId, run],
  );

  const stop = useCallback(() => abortRef.current?.abort(), []);
  const stopAwaiting = useCallback(() => setAwaitingSince(null), []);

  return { live, send, resume, stop, restore, awaitingSince, stopAwaiting, announcement };
}
