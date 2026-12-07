import { useQuery } from "@tanstack/react-query";
import { ExternalLinkIcon } from "lucide-react";
import { lazy, Suspense, useMemo, useState, type ComponentProps } from "react";
import { Link } from "react-router";

import { api } from "@/api/client";
import type { DatasetDetail } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import type { SourceDataset } from "./AnswerExtras";
import { datasetVariable } from "./turn";

const DatasetGrid = lazy(() => import("@/features/datasets/DatasetGrid"));

/** Streamdown's own inline-code look, so plain code spans are unchanged. */
const CODE = "rounded bg-muted px-1.5 py-0.5 font-mono text-sm";

function PeekDialog({ dataset, onClose }: { dataset: SourceDataset; onClose: () => void }) {
  const detail = useQuery({
    queryKey: ["dataset", dataset.id],
    queryFn: () => api<DatasetDetail>(`/api/v1/datasets/${dataset.id}`),
    staleTime: 5 * 60_000,
  });
  const profile = detail.data?.profile;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-5xl">
        <DialogHeader>
          <DialogTitle>{dataset.name}</DialogTitle>
          <DialogDescription>
            {profile
              ? `${profile.row_count.toLocaleString()} rows, ${profile.column_count} columns. Showing the first ${profile.sample_rows.length}.`
              : "A preview of the data this answer used."}
          </DialogDescription>
        </DialogHeader>
        {detail.isError ? (
          <p className="text-sm text-muted-foreground">This dataset could not be loaded.</p>
        ) : profile ? (
          <Suspense fallback={<Skeleton className="h-64 w-full rounded-xl" />}>
            <DatasetGrid columns={profile.columns} rows={profile.sample_rows} />
          </Suspense>
        ) : (
          <Skeleton className="h-64 w-full rounded-xl" role="status" aria-label="Loading preview" />
        )}
        <div className="flex justify-end">
          <Button asChild variant="outline" size="sm">
            <Link to={`/datasets/${dataset.id}`}>
              <ExternalLinkIcon /> Open dataset
            </Link>
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function DatasetCode({ dataset, children }: { dataset: SourceDataset; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={`Preview ${dataset.name}`}
        className={cn(
          CODE,
          "cursor-pointer underline decoration-dotted underline-offset-4 hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
        )}
      >
        {children}
      </button>
      {open && <PeekDialog dataset={dataset} onClose={() => setOpen(false)} />}
    </>
  );
}

/**
 * Streamdown components for an answer: inline code that names a dataset the answer used
 * (`df_sales`) opens a preview of that dataset; other inline code renders as usual.
 */
export function useDatasetCode(datasets: readonly SourceDataset[]) {
  const key = datasets.map((d) => `${d.id}:${d.name}`).join("|");
  return useMemo(() => {
    const byVariable = new Map(datasets.map((d) => [datasetVariable(d.name), d]));
    function InlineCode({ children, className, node: _node, ...rest }: ComponentProps<"code"> & { node?: unknown }) {
      const dataset = typeof children === "string" ? byVariable.get(children.trim()) : undefined;
      if (dataset) return <DatasetCode dataset={dataset}>{children}</DatasetCode>;
      return (
        <code className={cn(CODE, className)} data-streamdown="inline-code" {...rest}>
          {children}
        </code>
      );
    }
    return byVariable.size > 0 ? { inlineCode: InlineCode } : undefined;
    // `key` stands for `datasets`: a new array with the same datasets keeps the components.
  }, [key]);
}
