/**
 * Shared Tailwind class strings. All styling is Tailwind utilities; these constants only
 * keep repeated combinations consistent across pages.
 */

const focus = "focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-700";

export const ui = {
  page: "mx-auto w-full max-w-6xl p-5",
  h1: "mb-2 text-3xl font-bold",
  h2: "mb-3 text-xl font-semibold",
  h3: "mt-6 mb-2 text-base font-semibold",
  button: `cursor-pointer rounded-lg bg-sky-800 px-3.5 py-1.5 text-white hover:bg-sky-900 disabled:cursor-default disabled:opacity-50 dark:bg-sky-400 dark:text-stone-950 dark:hover:bg-sky-300 ${focus}`,
  link: `cursor-pointer px-1 text-sky-800 hover:underline disabled:cursor-default disabled:opacity-50 dark:text-sky-400 ${focus}`,
  danger: `cursor-pointer px-1 text-red-700 hover:underline dark:text-red-400 ${focus}`,
  anchor: "text-sky-800 hover:underline dark:text-sky-400",
  input: `rounded-lg border border-stone-300 bg-white px-2 py-1.5 text-stone-900 dark:border-stone-700 dark:bg-stone-900 dark:text-stone-100 ${focus}`,
  panel: "my-3 space-y-2 rounded-lg border border-stone-200 bg-white px-3.5 py-3 dark:border-stone-800 dark:bg-stone-900",
  panelRow: "my-3 flex items-center gap-2 rounded-lg border border-stone-200 bg-white px-3.5 py-3 dark:border-stone-800 dark:bg-stone-900",
  row: "flex items-center gap-2",
  muted: "text-stone-500 dark:text-stone-400",
  error: "my-2 rounded-lg bg-red-50 px-3 py-2 text-red-700 dark:bg-red-950 dark:text-red-300",
  pre: "overflow-x-auto rounded-lg bg-stone-100 p-2.5 font-mono text-sm dark:bg-stone-800",
  table: [
    "my-2 w-full border-collapse bg-white text-left dark:bg-stone-900",
    "[&_th]:border-b [&_th]:border-stone-200 [&_th]:px-2.5 [&_th]:py-1.5 [&_th]:text-sm [&_th]:font-semibold [&_th]:text-stone-500",
    "[&_td]:border-b [&_td]:border-stone-200 [&_td]:px-2.5 [&_td]:py-1.5 [&_td]:align-top",
    "dark:[&_th]:border-stone-800 dark:[&_th]:text-stone-400 dark:[&_td]:border-stone-800",
  ].join(" "),
} as const;

const STATUS: Record<string, string> = {
  ready: "bg-green-50 text-green-800 dark:bg-green-950 dark:text-green-300",
  failed: "bg-red-50 text-red-700 dark:bg-red-950 dark:text-red-300",
  processing: "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
  uploaded: "bg-amber-50 text-amber-800 dark:bg-amber-950 dark:text-amber-300",
};

/** Pill for a dataset status. */
export function statusClass(status: string): string {
  return `rounded-full px-2 py-0.5 text-xs ${STATUS[status] ?? "bg-stone-100 dark:bg-stone-800"}`;
}
