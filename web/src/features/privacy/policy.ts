/** The privacy policy from the API: the single source for what the UI says is masked. */
import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import type { PrivacyPolicy } from "@/api/types";

export function usePrivacyPolicy() {
  return useQuery({
    queryKey: ["privacy-policy"],
    queryFn: () => api<PrivacyPolicy>("/api/v1/privacy"),
    staleTime: Number.POSITIVE_INFINITY,
  });
}

/** "Names" for "PERSON"; falls back to a readable form of the type. */
export function entityLabel(policy: PrivacyPolicy | undefined, type: string): string {
  const known = policy?.masked.find((entity) => entity.type === type);
  if (known) return known.label;
  const words = type.toLowerCase().replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "9 values" / "1 value". */
export function valuesLabel(count: number): string {
  return `${count.toLocaleString()} ${count === 1 ? "value" : "values"}`;
}

/** Split text into plain parts and placeholders such as `<PERSON_1>`, for highlighting. */
export function splitPlaceholders(text: string): { text: string; placeholder: boolean }[] {
  const parts: { text: string; placeholder: boolean }[] = [];
  const pattern = /<[A-Z][A-Z_]*_\d+>/g;
  let position = 0;
  for (const match of text.matchAll(pattern)) {
    const start = match.index ?? 0;
    if (start > position) parts.push({ text: text.slice(position, start), placeholder: false });
    parts.push({ text: match[0], placeholder: true });
    position = start + match[0].length;
  }
  if (position < text.length) parts.push({ text: text.slice(position), placeholder: false });
  return parts;
}
