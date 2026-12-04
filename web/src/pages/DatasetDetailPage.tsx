import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeftIcon,
  CircleAlertIcon,
  Columns3Icon,
  EllipsisIcon,
  MessageSquarePlusIcon,
  RefreshCwIcon,
  Rows3Icon,
  ScanSearchIcon,
  Trash2Icon,
} from "lucide-react";
import { lazy, Suspense, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { toast } from "sonner";

import { api } from "../api/client";
import type { DatasetDetail, ProfileColumn } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { atLeast, useWorkspace } from "../hooks";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  fileKind,
  formatBytes,
  formatCount,
  formatShare,
  relativeTime,
  summarizeProfile,
} from "@/features/datasets/format";
import { ColumnCard } from "@/features/datasets/ColumnCard";
import { askAboutHref } from "@/features/datasets/DatasetCard";
import { StatusPill } from "@/features/datasets/StatusPill";
import { PersonalDataNotice } from "@/features/privacy/PersonalData";
import { ConfirmDialog } from "@/features/shell/ConfirmDialog";
import { Page, PageHeader } from "@/features/shell/page";

const DatasetGrid = lazy(() => import("@/features/datasets/DatasetGrid"));

export function DatasetDetailPage() {
  const { datasetId } = useParams();
  const { role } = useWorkspace();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [deleting, setDeleting] = useState(false);
  const detail = useQuery({
    queryKey: ["dataset", datasetId],
    queryFn: () => api<DatasetDetail>(`/api/v1/datasets/${datasetId}`),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === "processing" || status === "uploaded" ? 2000 : false;
    },
  });
  const refresh = useMutation({
    mutationFn: () => api(`/api/v1/datasets/${datasetId}/refresh`, { method: "POST" }),
    onSuccess: () => {
      toast.success("Refresh started", { description: "Bella is re-running the source query." });
      void queryClient.invalidateQueries({ queryKey: ["dataset", datasetId] });
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
  });

  async function saveNote(column: string, text: string) {
    const notes = { ...(detail.data?.column_notes ?? {}), [column]: text };
    const saved = await api<DatasetDetail>(`/api/v1/datasets/${datasetId}/column-notes`, {
      method: "PUT",
      body: JSON.stringify({ notes }),
    });
    queryClient.setQueryData(["dataset", datasetId], saved);
    toast.success(text ? `Saved the description of ${column}` : `Removed the description of ${column}`);
  }

  async function remove(name: string) {
    await api(`/api/v1/datasets/${datasetId}`, { method: "DELETE" });
    toast.success(`Deleted ${name}`);
    void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    void queryClient.invalidateQueries({ queryKey: ["palette"] });
    queryClient.removeQueries({ queryKey: ["dataset", datasetId] });
    void navigate("/datasets");
  }

  const back = (
    <Link
      to="/datasets"
      className="inline-flex items-center gap-1 rounded-sm text-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-3 focus-visible:ring-ring/50"
    >
      <ArrowLeftIcon className="size-3.5" aria-hidden="true" />
      Datasets
    </Link>
  );

  if (detail.error) {
    return (
      <Page>
        <PageHeader eyebrow={back} title="Dataset" />
        <ErrorNotice error={detail.error} />
      </Page>
    );
  }
  if (!detail.data) return <DetailSkeleton back={back} />;

  const d = detail.data;
  const canWrite = atLeast(role, "member");
  const kind = fileKind(d);
  const busy = d.status === "processing" || d.status === "uploaded";

  return (
    <Page>
      <PageHeader
        eyebrow={back}
        title={
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="min-w-0 wrap-break-word">{d.name}</span>
            <StatusPill status={d.status} />
          </span>
        }
        description={
          <span className="inline-flex flex-wrap items-center gap-x-1.5">
            <kind.icon className="size-3.5" aria-hidden="true" />
            {d.connection_id ? "Imported from a database" : d.original_filename}
            {d.sheet_name && <span>· sheet {d.sheet_name}</span>}
            {!d.connection_id && <span>· {formatBytes(d.size_bytes)}</span>}
            <span>
              · updated <time dateTime={d.updated_at}>{relativeTime(d.updated_at)}</time>
            </span>
          </span>
        }
        actions={
          <>
            {d.status === "ready" && (
              <Button asChild>
                <Link to={askAboutHref(d.id)}>
                  <MessageSquarePlusIcon data-icon="inline-start" />
                  Ask about it
                </Link>
              </Button>
            )}
            {canWrite && d.source_query && (
              <Button variant="outline" onClick={() => refresh.mutate()} disabled={busy || refresh.isPending}>
                {refresh.isPending ? <Spinner /> : <RefreshCwIcon data-icon="inline-start" />}
                Refresh
              </Button>
            )}
            {canWrite && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button variant="outline" size="icon" aria-label="More dataset actions">
                    <EllipsisIcon />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(true)}>
                    <Trash2Icon /> Delete dataset…
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            )}
            {canWrite && (
              <ConfirmDialog
                open={deleting}
                onOpenChange={setDeleting}
                title={`Delete ${d.name}?`}
                description="The dataset and its file are removed for everyone in this workspace. Conversations that used it keep their answers but can't run new code on it."
                confirmLabel="Delete dataset"
                onConfirm={() => remove(d.name)}
              />
            )}
          </>
        }
      />
      <ErrorNotice error={refresh.error} />

      {d.error_message && (
        <div role="alert" className="mb-6 flex gap-2.5 rounded-lg border border-destructive/30 bg-destructive/5 px-3.5 py-3 text-sm text-destructive">
          <CircleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          <p>{d.error_message}</p>
        </div>
      )}

      {busy && !d.profile && (
        <div className="mb-6 flex items-center gap-3 rounded-xl border bg-card p-4 text-sm text-muted-foreground" role="status">
          <Spinner />
          Bella is reading and profiling this dataset. This page updates when it's ready.
        </div>
      )}

      {d.profile && <ProfileOverview rowCount={d.profile.row_count} columns={d.profile.columns} />}

      {d.source_query && (
        <section className="mb-8" aria-labelledby="source-query">
          <SectionTitle id="source-query">Source query</SectionTitle>
          <pre className="overflow-x-auto rounded-xl border bg-muted/40 p-4 font-mono text-[0.8rem] leading-6">
            <code>{d.source_query}</code>
          </pre>
        </section>
      )}

      {d.profile && (
        <>
          <section className="mb-8" aria-labelledby="columns">
            <SectionTitle id="columns" count={d.profile.columns.length}>
              Columns
            </SectionTitle>
            <p className="mb-3 text-sm text-muted-foreground">
              {canWrite
                ? "Describe what a column means, its unit or its codes: Bella reads these descriptions before it analyses the data."
                : "Descriptions written by your workspace: Bella reads them before it analyses the data."}
            </p>
            <PersonalDataNotice columns={d.profile.columns} />
            <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {d.profile.columns.map((c) => (
                <li key={c.name}>
                  <ColumnCard
                    column={c}
                    rowCount={d.profile!.row_count}
                    note={d.column_notes?.[c.name] ?? ""}
                    onSaveNote={canWrite ? (text) => saveNote(c.name, text) : undefined}
                  />
                </li>
              ))}
            </ul>
          </section>

          <section aria-labelledby="sample">
            <SectionTitle id="sample" count={d.profile.sample_rows.length}>
              Sample rows
            </SectionTitle>
            {d.profile.sample_rows.length === 0 ? (
              <p className="text-sm text-muted-foreground">No rows.</p>
            ) : (
              <Suspense fallback={<Skeleton className="h-72 w-full rounded-xl" />}>
                <DatasetGrid columns={d.profile.columns} rows={d.profile.sample_rows} />
              </Suspense>
            )}
          </section>
        </>
      )}
    </Page>
  );
}

function SectionTitle({ id, children, count }: { id: string; children: string; count?: number }) {
  return (
    <h2 id={id} className="mb-3 flex items-baseline gap-2 text-base font-semibold">
      {children}
      {count !== undefined && (
        <span className="text-sm font-normal text-muted-foreground tabular-nums">{count.toLocaleString()}</span>
      )}
    </h2>
  );
}

function ProfileOverview({ rowCount, columns }: { rowCount: number; columns: ProfileColumn[] }) {
  const summary = summarizeProfile(rowCount, columns);
  const stats = [
    { label: "Rows", value: formatCount(rowCount), icon: Rows3Icon, hint: null },
    { label: "Columns", value: formatCount(columns.length), icon: Columns3Icon, hint: null },
    {
      label: "Missing values",
      value: formatCount(summary.missing),
      icon: ScanSearchIcon,
      hint:
        summary.missing === 0
          ? "No gaps"
          : `${formatShare(summary.missingShare)} of cells, in ${summary.columnsWithMissing} column${summary.columnsWithMissing === 1 ? "" : "s"}`,
    },
  ];
  return (
    <dl className="mb-8 grid grid-cols-1 gap-3 sm:grid-cols-3">
      {stats.map(({ label, value, icon: Icon, hint }) => (
        <div key={label} className="rounded-xl border bg-card p-4">
          <dt className="flex items-center gap-2 text-sm text-muted-foreground">
            <Icon className="size-4" aria-hidden="true" />
            {label}
          </dt>
          <dd className="mt-1.5 text-2xl font-semibold tracking-tight tabular-nums">{value}</dd>
          {hint && <dd className="mt-0.5 text-xs text-muted-foreground">{hint}</dd>}
        </div>
      ))}
    </dl>
  );
}

function DetailSkeleton({ back }: { back: React.ReactNode }) {
  return (
    <Page>
      <div className="mb-6 space-y-2" aria-label="Loading dataset">
        {back}
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-4 w-80 max-w-full" />
      </div>
      <div className="mb-8 grid grid-cols-1 gap-3 sm:grid-cols-3">
        {[0, 1, 2].map((i) => (
          <Skeleton key={i} className="h-24 rounded-xl" />
        ))}
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <Skeleton key={i} className="h-32 rounded-xl" />
        ))}
      </div>
    </Page>
  );
}
