/** Pure helpers for the workspace glossary (unit-tested). */
import type { GlossaryTerm } from "@/api/types";

export const TERM_MAX = 120;
export const DEFINITION_MAX = 2000;
export const SYNONYMS_MAX = 10;

/** "LR, claims ratio,, lr" → ["LR", "claims ratio"]: trimmed, no repeats (ignoring case). */
export function parseSynonyms(text: string, term = ""): string[] {
  const seen = new Set([term.trim().toLowerCase()]);
  const out: string[] = [];
  for (const raw of text.split(",")) {
    const value = raw.replace(/\s+/g, " ").trim();
    if (value && !seen.has(value.toLowerCase())) {
      seen.add(value.toLowerCase());
      out.push(value);
    }
  }
  return out;
}

export interface TermForm {
  term: string;
  definition: string;
  synonyms: string;
}

export type TermErrors = Partial<Record<keyof TermForm, string>>;

/** Client-side checks matching the API's rules. */
export function validateTerm(form: TermForm): TermErrors {
  const errors: TermErrors = {};
  const term = form.term.trim();
  if (!term) errors.term = "Enter the term.";
  else if (term.length > TERM_MAX) errors.term = `Use ${TERM_MAX} characters or fewer.`;
  const definition = form.definition.trim();
  if (!definition) errors.definition = "Say how your organisation defines it.";
  else if (definition.length > DEFINITION_MAX) errors.definition = `Use ${DEFINITION_MAX} characters or fewer.`;
  const synonyms = parseSynonyms(form.synonyms, form.term);
  if (synonyms.length > SYNONYMS_MAX) errors.synonyms = `Use up to ${SYNONYMS_MAX} other names.`;
  else if (synonyms.some((s) => s.length > TERM_MAX)) errors.synonyms = `Keep each name to ${TERM_MAX} characters.`;
  return errors;
}

export function termPayload(form: TermForm): { term: string; definition: string; synonyms: string[] } {
  return {
    term: form.term.replace(/\s+/g, " ").trim(),
    definition: form.definition.trim(),
    synonyms: parseSynonyms(form.synonyms, form.term),
  };
}

/** Terms whose name, other names or definition contain every word of `query`. */
export function filterTerms(terms: readonly GlossaryTerm[], query: string): GlossaryTerm[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return [...terms];
  return terms.filter((t) => {
    const haystack = [t.term, ...t.synonyms, t.definition].join(" ").toLowerCase();
    return words.every((w) => haystack.includes(w));
  });
}
