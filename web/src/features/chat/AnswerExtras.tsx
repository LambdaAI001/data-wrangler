/**
 * The parts around an answer that make it feel like a research tool: the datasets it used
 * (sources), suggested next questions (related) and a helpful / not helpful rating.
 */
import { useQueryClient } from "@tanstack/react-query";
import { ArrowUpRightIcon, DatabaseIcon, ThumbsDownIcon, ThumbsUpIcon } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { Feedback } from "@/api/types";
import { MessageAction } from "@/components/ai-elements/message";
import { Button } from "@/components/ui/button";
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

export interface SourceDataset {
  id: string;
  name: string;
}

/** "Sources": the datasets the answer's code read, each linking to its page. */
export function SourcesRow({ datasets }: { datasets: readonly SourceDataset[] }) {
  if (datasets.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label="Sources">
      <span className="mr-0.5 text-xs font-medium text-muted-foreground">Sources</span>
      {datasets.map((d) => (
        <Link
          key={d.id}
          to={`/datasets/${d.id}`}
          className="inline-flex max-w-64 items-center gap-1.5 rounded-full border bg-muted/40 px-2.5 py-0.5 text-xs text-foreground/80 transition-colors hover:border-brand/40 hover:bg-brand/5 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          title={`Open ${d.name}`}
        >
          <DatabaseIcon className="size-3 shrink-0 text-brand" aria-hidden="true" />
          <span className="truncate">{d.name}</span>
        </Link>
      ))}
    </div>
  );
}

/** "Related": suggested next questions; choosing one asks it straight away. */
export function RelatedQuestions({
  questions,
  onAsk,
  title = "Related",
  label = "Related questions",
}: {
  questions: readonly string[];
  onAsk: (question: string) => void;
  /** The heading; replies to a clarifying question use "Choose one". */
  title?: string;
  label?: string;
}) {
  if (questions.length === 0) return null;
  return (
    <section aria-label={label} className="mt-1">
      <h3 className="mb-1 text-sm font-semibold">{title}</h3>
      <ul className="m-0 list-none divide-y border-y p-0">
        {questions.map((question) => (
          <li key={question}>
            <button
              type="button"
              onClick={() => onAsk(question)}
              className="group/related flex w-full items-center justify-between gap-3 py-2.5 text-left text-sm text-foreground/85 transition-colors hover:text-brand focus-visible:text-brand focus-visible:outline-none"
            >
              <span>{question}</span>
              <ArrowUpRightIcon
                className="size-4 shrink-0 text-muted-foreground transition-transform group-hover/related:translate-x-0.5 group-hover/related:-translate-y-0.5 group-hover/related:text-brand"
                aria-hidden="true"
              />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

const REASONS = ["Wrong numbers", "Misunderstood the question", "Chart is wrong", "Too slow"];

/** Thumbs up / down. Down asks what went wrong (optional). Clicking a chosen thumb clears it. */
export function FeedbackActions({
  conversationId,
  messageId,
  initial,
}: {
  conversationId: string;
  messageId: string;
  initial: Feedback | null;
}) {
  const queryClient = useQueryClient();
  const [rating, setRating] = useState<1 | -1 | null>(initial?.rating ?? null);
  const [asking, setAsking] = useState(false);
  const [comment, setComment] = useState(initial?.comment ?? "");
  const url = `/api/v1/conversations/${conversationId}/messages/${messageId}/feedback`;

  async function save(next: 1 | -1 | null, text: string | null) {
    const previous = rating;
    setRating(next);
    try {
      if (next === null) await api(url, { method: "DELETE" });
      else await api(url, { method: "PUT", body: JSON.stringify({ rating: next, comment: text }) });
      void queryClient.invalidateQueries({ queryKey: ["conversation", conversationId] });
      return true;
    } catch {
      setRating(previous);
      toast.error("Could not save your feedback");
      return false;
    }
  }

  async function rate(next: 1 | -1) {
    if (rating === next) {
      await save(null, null);
      return;
    }
    if (await save(next, null)) {
      if (next === 1) toast.success("Thanks for the feedback");
      else setAsking(true);
    }
  }

  async function submitComment() {
    const text = comment.trim();
    setAsking(false);
    if (text && (await save(-1, text))) toast.success("Thanks, that helps Bella improve");
  }

  return (
    <Popover open={asking} onOpenChange={setAsking}>
      <PopoverAnchor asChild>
        <span className="inline-flex">
          <MessageAction
            tooltip={rating === 1 ? "Helpful (click to undo)" : "Helpful"}
            aria-pressed={rating === 1}
            onClick={() => void rate(1)}
          >
            <ThumbsUpIcon className={cn(rating === 1 && "fill-current text-brand")} />
          </MessageAction>
          <MessageAction
            tooltip={rating === -1 ? "Not helpful (click to undo)" : "Not helpful"}
            aria-pressed={rating === -1}
            onClick={() => void rate(-1)}
          >
            <ThumbsDownIcon className={cn(rating === -1 && "fill-current text-foreground")} />
          </MessageAction>
        </span>
      </PopoverAnchor>
      <PopoverContent align="end" className="w-80 space-y-3">
        <div>
          <p className="text-sm font-medium">What went wrong?</p>
          <p className="text-xs text-muted-foreground">Optional. Your workspace admins can review this.</p>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {REASONS.map((reason) => (
            <button
              key={reason}
              type="button"
              onClick={() => setComment((c) => (c.includes(reason) ? c : c ? `${c}; ${reason}` : reason))}
              className="rounded-full border px-2.5 py-0.5 text-xs transition-colors hover:border-brand/40 hover:bg-brand/5 focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
            >
              {reason}
            </button>
          ))}
        </div>
        <Textarea
          value={comment}
          onChange={(event) => setComment(event.target.value)}
          placeholder="Tell us more (optional)"
          aria-label="What went wrong"
          maxLength={2000}
          className="min-h-20 text-sm"
        />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" size="sm" onClick={() => setAsking(false)}>
            Skip
          </Button>
          <Button type="button" size="sm" onClick={() => void submitComment()} disabled={!comment.trim()}>
            Send
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
