import type { Dataset } from "@/api/types";

export type DatasetSort = "recent" | "name" | "rows";

export const SORT_LABELS: Record<DatasetSort, string> = {
  recent: "Newest first",
  name: "Name (A–Z)",
  rows: "Most rows",
};

/** Newest first, by when the dataset was added. */
export function byNewest(a: Dataset, b: Dataset): number {
  return Date.parse(b.created_at) - Date.parse(a.created_at);
}

/** Filter by a case-insensitive match on the name or file name, then sort. */
export function filterDatasets(items: readonly Dataset[], query: string, sort: DatasetSort): Dataset[] {
  const needle = query.trim().toLowerCase();
  const matches = needle
    ? items.filter((d) => `${d.name} ${d.original_filename}`.toLowerCase().includes(needle))
    : [...items];
  if (sort === "name") return matches.sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));
  if (sort === "rows") return matches.sort((a, b) => (b.row_count ?? -1) - (a.row_count ?? -1));
  return matches.sort(byNewest);
}
