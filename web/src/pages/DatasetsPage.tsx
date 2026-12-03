import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronRightIcon, ShieldCheckIcon } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";

import { api } from "../api/client";
import type { Dataset, Page as ApiPage } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { atLeast, useWorkspace } from "../hooks";
import { Skeleton } from "@/components/ui/skeleton";
import { fileKind, formatBytes, formatCount, relativeTime } from "@/features/datasets/format";
import { ImportDialog } from "@/features/datasets/ImportDialog";
import { StatusPill } from "@/features/datasets/StatusPill";
import { UploadZone } from "@/features/datasets/UploadZone";
import { EmptyState, Page, PageHeader } from "@/features/shell/page";
import { Pager } from "@/features/shell/Pager";

export { formatBytes };

const PAGE_SIZE = 24;

export function DatasetsPage() {
  const { workspace, role } = useWorkspace();
  const canWrite = atLeast(role, "member");
  const [offset, setOffset] = useState(0);
  const datasets = useQuery({
    queryKey: ["datasets", workspace?.id, "list", offset],
    queryFn: () => api<ApiPage<Dataset>>(`/api/v1/datasets?limit=${PAGE_SIZE}&offset=${offset}`),
    enabled: !!workspace,
    placeholderData: keepPreviousData,
    // Uploads finish in the background: poll while anything is still being processed.
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "processing" || d.status === "uploaded")
        ? 2000
        : false,
  });
  const items = datasets.data?.items ?? [];

  return (
    <Page>
      <PageHeader
        title="Datasets"
        description="Files and query results Bella can analyse. Bella profiles each one so it knows the columns before it writes code."
        actions={canWrite && workspace ? <ImportDialog workspaceId={workspace.id} /> : undefined}
      />
      {canWrite && workspace && (
        <section aria-label="Upload" className="mb-6">
          <UploadZone workspaceId={workspace.id} />
        </section>
      )}
      <ErrorNotice error={datasets.error} />

      {datasets.isPending ? (
        <DatasetSkeletons />
      ) : items.length === 0 && offset === 0 ? (
        <EmptyState
          title="No datasets yet"
          description={
            canWrite
              ? "Upload a spreadsheet or import a query result, then ask Bella about it in Chat."
              : "Nobody has added data to this workspace yet. Ask a member to upload some."
          }
        />
      ) : (
        <>
          <ul
            className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3"
            aria-busy={datasets.isFetching && datasets.isPlaceholderData}
          >
            {items.map((d) => (
              <li key={d.id}>
                <DatasetCard dataset={d} />
              </li>
            ))}
          </ul>
          <Pager
            label="Datasets"
            offset={offset}
            limit={PAGE_SIZE}
            count={items.length}
            total={datasets.data?.total ?? 0}
            onChange={setOffset}
          />
        </>
      )}
    </Page>
  );
}

function DatasetCard({ dataset: d }: { dataset: Dataset }) {
  const kind = fileKind(d);
  return (
    <Link
      to={`/datasets/${d.id}`}
      className="group flex h-full flex-col gap-3 rounded-xl border bg-card p-4 transition-[border-color,box-shadow] outline-none hover:border-primary/30 hover:shadow-sm focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      <div className="flex items-start gap-3">
        <span className={`flex size-10 shrink-0 items-center justify-center rounded-lg ${kind.tone}`} aria-hidden="true">
          <kind.icon className="size-5" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate font-medium group-hover:text-primary">{d.name}</p>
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
      <div className="mt-auto flex items-center justify-between text-xs text-muted-foreground">
        <span>
          {kind.label} · updated <time dateTime={d.updated_at}>{relativeTime(d.updated_at)}</time>
        </span>
        {d.personal_data && d.personal_data.length > 0 && (
          <span
            className="ml-auto mr-1 inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-400"
            title="Personal data in this dataset is masked before anything is sent to the AI model."
          >
            <ShieldCheckIcon className="size-3.5" aria-hidden="true" />
            Personal data protected
          </span>
        )}
        <ChevronRightIcon className="size-4 transition-transform group-hover:translate-x-0.5" aria-hidden="true" />
      </div>
    </Link>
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

function DatasetSkeletons() {
  return (
    <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-label="Loading datasets">
      {Array.from({ length: 6 }, (_, i) => (
        <li key={i} className="flex flex-col gap-3 rounded-xl border bg-card p-4">
          <div className="flex items-center gap-3">
            <Skeleton className="size-10 rounded-lg" />
            <div className="flex-1 space-y-1.5">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-3 w-1/2" />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <Skeleton className="h-10" />
            <Skeleton className="h-10" />
            <Skeleton className="h-10" />
          </div>
          <Skeleton className="h-3 w-1/3" />
        </li>
      ))}
    </ul>
  );
}
