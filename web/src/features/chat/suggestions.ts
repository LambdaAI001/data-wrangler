/**
 * Starter questions generated from dataset profiles (column names and pandas dtypes).
 * Pure and deterministic: the same profiles always give the same suggestions.
 */

export interface ProfiledDataset {
  name: string;
  columns: ReadonlyArray<{ name: string; dtype: string }>;
}

const ID_LIKE = /(^id$|^id_|_id$|^uuid$|^key$|_key$|^index$)/i;
const DATE_NAME = /(date|month|year|period|quarter|week|day|time|_at$)/i;

type Kind = "numeric" | "date" | "category" | "other";

export function columnKind(name: string, dtype: string): Kind {
  const type = dtype.toLowerCase();
  if (type.startsWith("datetime") || type.startsWith("period")) return "date";
  if (ID_LIKE.test(name)) return "other";
  if (/^(u?int|float|decimal|double)/.test(type) || type === "number") {
    // A numeric "year" or "month" column reads better as the time axis.
    return /^(year|month|quarter|week)$/i.test(name) ? "date" : "numeric";
  }
  if (DATE_NAME.test(name) && (type === "object" || type.startsWith("string"))) return "date";
  if (type === "object" || type.startsWith("string") || type === "category" || type === "bool" || type === "boolean") {
    return "category";
  }
  return "other";
}

const pretty = (column: string): string => column.replace(/_/g, " ").trim();

/** Up to five questions for one dataset, best first. */
export function questionsFor(dataset: ProfiledDataset): string[] {
  const byKind = (kind: Kind) =>
    dataset.columns.filter((c) => columnKind(c.name, c.dtype) === kind).map((c) => c.name);
  const numeric = byKind("numeric");
  const dates = byKind("date");
  const categories = byKind("category");
  const out: string[] = [];
  const [num, num2] = numeric;
  const [date] = dates;
  const [cat, cat2] = categories;
  if (num && date) out.push(`What is the trend of ${pretty(num)} over ${pretty(date)}?`);
  if (num && cat) out.push(`Top 10 ${pretty(cat)} by total ${pretty(num)}`);
  if (num && num2) out.push(`How are ${pretty(num)} and ${pretty(num2)} related?`);
  if (cat && !num) out.push(`How are records in ${dataset.name} distributed by ${pretty(cat)}?`);
  if (num && cat2) out.push(`Compare average ${pretty(num)} across ${pretty(cat2)}`);
  if (num && !cat && !date) out.push(`Summarise the distribution of ${pretty(num)}`);
  out.push(`Summarise ${dataset.name}: what stands out?`);
  return out;
}

export const GENERIC_SUGGESTIONS = [
  "What datasets do I have, and what is in them?",
  "Summarise my data: what stands out?",
  "Which columns have missing values?",
];

/** Interleave the datasets' questions (first question of each, then the second…), deduped. */
export function suggestQuestions(datasets: readonly ProfiledDataset[], max = 4): string[] {
  if (datasets.length === 0) return GENERIC_SUGGESTIONS.slice(0, max);
  const lists = datasets.map(questionsFor);
  const seen = new Set<string>();
  const out: string[] = [];
  for (let round = 0; out.length < max; round++) {
    let added = false;
    for (const list of lists) {
      const question = list[round];
      if (question === undefined) continue;
      added = true;
      if (!seen.has(question)) {
        seen.add(question);
        out.push(question);
        if (out.length >= max) break;
      }
    }
    if (!added) break;
  }
  return out;
}
