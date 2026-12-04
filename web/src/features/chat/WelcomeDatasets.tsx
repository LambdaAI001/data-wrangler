import { ArrowRightIcon, CheckIcon, DatabaseIcon, UploadIcon } from "lucide-react";
import { Link } from "react-router";

import type { Dataset } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { atLeast, useWorkspace } from "@/hooks";
import { cn } from "@/lib/utils";

/** The welcome screen shows only the newest few; "See all" and @ reach the rest. */
export const RECENT_DATASETS = 3;

/** The newest datasets (the API lists newest first), plus any already picked further down. */
export function visibleDatasets(ready: readonly Dataset[], selected: readonly string[]): Dataset[] {
  const recent = ready.slice(0, RECENT_DATASETS);
  const picked = ready.filter((d) => selected.includes(d.id) && !recent.includes(d));
  return [...recent, ...picked];
}

export interface WelcomeDatasetsProps {
  ready: Dataset[];
  loading: boolean;
  selected: string[];
  onToggle: (id: string) => void;
  onUseAll: () => void;
}

/** Pick which datasets a new chat uses: the newest few as pills, with a link to all of them. */
export function WelcomeDatasets({ ready, loading, selected, onToggle, onUseAll }: WelcomeDatasetsProps) {
  const shown = visibleDatasets(ready, selected);
  const hidden = ready.length - shown.length;

  return (
    <section className="mt-6 w-full space-y-2" aria-labelledby="pick-datasets">
      <div className="flex items-center justify-between gap-2">
        <h2 id="pick-datasets" className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          <DatabaseIcon className="size-3.5" aria-hidden="true" />
          {selected.length === 0
            ? ready.length > 0
              ? "Using all ready datasets"
              : "Your data"
            : `Using ${selected.length} selected dataset${selected.length === 1 ? "" : "s"}`}
        </h2>
        {selected.length > 0 && (
          <Button type="button" variant="link" size="xs" onClick={onUseAll}>
            Use all
          </Button>
        )}
      </div>
      {loading ? (
        <div className="flex gap-2">
          <Skeleton className="h-7 w-28 rounded-full" />
          <Skeleton className="h-7 w-24 rounded-full" />
          <Skeleton className="h-7 w-32 rounded-full" />
        </div>
      ) : ready.length === 0 ? (
        <FirstRun />
      ) : (
        <div className="flex flex-wrap items-center gap-1.5">
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label="Recent datasets">
            {shown.map((d) => {
              const on = selected.includes(d.id);
              return (
                <li key={d.id} className="max-w-full min-w-0">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    aria-pressed={on}
                    onClick={() => onToggle(d.id)}
                    className={cn(
                      "max-w-full rounded-full font-normal sm:max-w-72",
                      on && "border-brand/50 bg-brand/10 text-brand hover:bg-brand/15 hover:text-brand",
                    )}
                    title={d.row_count !== null ? `${d.name} · ${d.row_count.toLocaleString("en-US")} rows` : d.name}
                  >
                    {on ? <CheckIcon aria-hidden="true" /> : <DatabaseIcon aria-hidden="true" />}
                    <span className="truncate">{d.name}</span>
                  </Button>
                </li>
              );
            })}
          </ul>
          {hidden > 0 && (
            <Button asChild variant="link" size="sm" className="font-normal">
              <Link to="/datasets">
                See all {ready.length} datasets <ArrowRightIcon aria-hidden="true" />
              </Link>
            </Button>
          )}
        </div>
      )}
    </section>
  );
}

/** A new workspace: say what to do first, instead of an empty picker and no suggestions. */
function FirstRun() {
  const { role } = useWorkspace();
  const canUpload = atLeast(role, "member");
  return (
    <div className="rounded-xl border border-dashed px-4 py-4 text-sm">
      <p className="font-medium">Start with some data</p>
      {canUpload ? (
        <>
          <ol className="mt-1 list-decimal space-y-0.5 pl-5 text-muted-foreground">
            <li>Drop a CSV, Excel, JSON or Parquet file on the box above, or upload it on the Datasets page.</li>
            <li>Bella profiles it in a few seconds and suggests questions.</li>
            <li>Ask in plain language; every number comes with the code behind it.</li>
          </ol>
          <Button asChild size="sm" className="mt-3">
            <Link to="/datasets">
              <UploadIcon data-icon="inline-start" /> Upload or import data
            </Link>
          </Button>
        </>
      ) : (
        <p className="mt-1 text-muted-foreground">
          This workspace has no data yet, and viewers can't add any. Ask a member or admin to upload a
          dataset, then come back to ask about it.
        </p>
      )}
    </div>
  );
}
