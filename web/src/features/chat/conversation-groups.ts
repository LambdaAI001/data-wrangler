import type { ConversationSummary } from "@/api/types";
import { splitQuestion } from "./mentions";

export interface ConversationGroup {
  label: "Pinned" | "Today" | "Yesterday" | "Previous 7 days" | "Older";
  items: ConversationSummary[];
}

const DAY_MS = 86_400_000;

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/** The API titles a conversation with the first 80 characters of its first question. */
export const TITLE_MAX_CHARS = 80;

export function conversationTitle(c: Pick<ConversationSummary, "title">): string {
  // Older titles start with the dataset hint ("Using @sales: …"): show the question only.
  const text = splitQuestion(c.title ?? "").text.trim();
  const title = text.charAt(0).toUpperCase() + text.slice(1);
  if (!title) return "Untitled conversation";
  // A title at the limit was cut mid-question: say so rather than end on half a word.
  return (c.title ?? "").length >= TITLE_MAX_CHARS ? `${title.replace(/\s+\S*$/, "")}…` : title;
}

/**
 * Group conversations: pinned ones first, the rest by last activity in the viewer's local
 * time, filtering by a case-insensitive title search. Groups keep the input order and empty
 * groups are dropped.
 */
export function groupConversations(
  items: readonly ConversationSummary[],
  now: Date,
  query = "",
): ConversationGroup[] {
  const today = startOfDay(now);
  const needle = query.trim().toLowerCase();
  const groups: ConversationGroup[] = [
    { label: "Pinned", items: [] },
    { label: "Today", items: [] },
    { label: "Yesterday", items: [] },
    { label: "Previous 7 days", items: [] },
    { label: "Older", items: [] },
  ];
  for (const item of items) {
    if (needle && !conversationTitle(item).toLowerCase().includes(needle)) continue;
    const time = new Date(item.last_activity_at).getTime();
    const index = item.pinned_at
      ? 0
      : Number.isNaN(time)
        ? 4
        : time >= today
          ? 1
          : time >= today - DAY_MS
            ? 2
            : time >= today - 7 * DAY_MS
              ? 3
              : 4;
    groups[index]?.items.push(item);
  }
  return groups.filter((g) => g.items.length > 0);
}
