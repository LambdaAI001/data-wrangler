/**
 * The composer's @ menu. Choosing a dataset turns it into a chip; on send the chips become a
 * plain-text hint at the start of the question ("Using @sales.csv: ..."). The agent reads
 * the hint like any other text; it does not change which datasets the conversation can use.
 */

export interface MentionQuery {
  /** Index of the "@" in the text. */
  start: number;
  /** What was typed after the "@" (may be empty). */
  query: string;
}

/** The "@word" being typed just before the caret, if any. */
export function findMentionQuery(text: string, caret: number): MentionQuery | null {
  const before = text.slice(0, caret);
  const match = /(^|\s)@([^\s@]*)$/.exec(before);
  if (!match) return null;
  const query = match[2] ?? "";
  return { start: caret - query.length - 1, query };
}

/** Remove the "@word" being typed (the chosen dataset becomes a chip instead). */
export function removeMentionQuery(
  text: string,
  mention: MentionQuery,
): { text: string; caret: number } {
  const end = mention.start + 1 + mention.query.length;
  return { text: text.slice(0, mention.start) + text.slice(end), caret: mention.start };
}

export function filterMentionOptions<T extends { name: string }>(
  options: readonly T[],
  query: string,
  limit = 8,
): T[] {
  const needle = query.toLowerCase();
  const starts = options.filter((o) => o.name.toLowerCase().startsWith(needle));
  const contains = options.filter(
    (o) => !o.name.toLowerCase().startsWith(needle) && o.name.toLowerCase().includes(needle),
  );
  return [...starts, ...contains].slice(0, limit);
}

/** The question as sent: "Using @a.csv and @b.csv: <text>". */
export function buildQuestion(text: string, mentioned: readonly string[]): string {
  const question = text.trim();
  const names = [...new Set(mentioned)].map((name) => `@${name}`);
  if (names.length === 0 || !question) return question;
  const list =
    names.length === 1
      ? names[0]
      : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
  return `Using ${list}: ${question}`;
}

const HINT = /^Using (@.+?): ([\s\S]*)$/;

/**
 * A sent question split back into its dataset hint and the question itself, so the hint
 * shows as chips (and stays out of titles) instead of as "Using @a and @b: …" text.
 */
export function splitQuestion(question: string): { datasets: string[]; text: string } {
  const match = HINT.exec(question);
  if (!match?.[1] || match[2] === undefined) return { datasets: [], text: question };
  const datasets = match[1]
    .slice(1)
    .split(/(?:, | and )@/)
    .map((name) => name.trim())
    .filter(Boolean);
  return { datasets, text: match[2] };
}
