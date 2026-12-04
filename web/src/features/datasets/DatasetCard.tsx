import { ChevronRightIcon, MessageSquareTextIcon, ShieldCheckIcon } from "lucide-react";
import { Link } from "react-router";

import type { Dataset } from "@/api/types";
import { Button } from "@/components/ui/button";

import { fileKind, formatBytes, formatCount, relativeTime } from "./format";
import { StatusPill } from "./StatusPill";

/** A new chat with this dataset already picked (see NewChat's ?datasets=). */
export function askAboutHref(...ids: string[]): string {
  return `/chat?datasets=${ids.join(",")}`;
}

/**
 * One dataset in the list. The whole card opens the dataset; a ready one also offers Ask,
 * which starts a chat about it. (The card link is stretched over the card so the Ask button
 * can sit on top of it without nesting links.)
 */
export function DatasetCard({ dataset: d }: { dataset: Dataset }) {
  const kind = fileKind(d);
  return (
    <div className="group relative flex h-full flex-col gap-3 rounded-xl border bg-card p-4 transition-[border-color,box-shadow] focus-within:ring-3 focus-within:ring-ring/50 hover:border-primary/30 hover:shadow-sm">
      <div className="flex items-start gap-3">
        <span className={`flex size-10 shrink-0 items-center justify-center rounded-lg ${kind.tone}`} aria-hidden="true">
          <kind.icon className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <Link
            to={`/datasets/${d.id}`}
            className="block truncate font-medium outline-none group-hover:text-primary after:absolute after:inset-0 after:rounded-xl"
          >
            {d.name}
          </Link>
          <p className="truncate text-xs text-muted-foreground">
            {d.connection_id ? "Database import" : d.original_filename}
            {d.sheet_name ? ` · ${d.sheet_name}` : ""}
          </p>
        </div>
        <StatusPill status={d.status} />
      </div>
      {d.status === "failed" && d.error_message ? (
        <p className="line-clamp-2 text-xs text-destructive">{d.error_message}</p>
      ) : (
        <dl className="grid grid-cols-3 gap-2 text-xs">
          <Stat label="Rows" value={formatCount(d.row_count)} />
          <Stat label="Columns" value={formatCount(d.column_count)} />
          <Stat label={d.connection_id ? "Source" : "Size"} value={d.connection_id ? kind.label : formatBytes(d.size_bytes)} />
        </dl>
      )}
      <div className="mt-auto flex items-center gap-2 text-xs text-muted-foreground">
        <span className="min-w-0 flex-1 truncate">
          {kind.label} · updated <time dateTime={d.updated_at}>{relativeTime(d.updated_at)}</time>
        </span>
        {d.personal_data && d.personal_data.length > 0 && (
          <span
            className="inline-flex shrink-0 items-center gap-1 text-emerald-700 dark:text-emerald-400"
            title="Personal data in this dataset is masked before anything is sent to the AI model."
          >
            <ShieldCheckIcon className="size-3.5" aria-hidden="true" />
            <span className="sr-only">Personal data </span>
            <span>Protected</span>
          </span>
        )}
        {d.status === "ready" ? (
          <Button asChild size="sm" variant="secondary" className="relative z-10 h-7 gap-1 px-2.5 text-xs">
            <Link to={askAboutHref(d.id)} aria-label={`Ask about ${d.name}`}>
              <MessageSquareTextIcon aria-hidden="true" /> Ask
            </Link>
          </Button>
        ) : (
          <ChevronRightIcon className="size-4 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
        )}
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-md bg-muted/60 px-2 py-1.5">
      <dt className="text-[0.65rem] tracking-wide text-muted-foreground uppercase">{label}</dt>
      <dd className="truncate font-medium tabular-nums">{value}</dd>
    </div>
  );
}
