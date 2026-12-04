import { useQuery } from "@tanstack/react-query";
import { SearchIcon } from "lucide-react";
import { useMemo, useState } from "react";

import { api } from "../api/client";
import type { Dataset, Page as ApiPage } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { atLeast, useWorkspace } from "../hooks";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { DatasetCard } from "@/features/datasets/DatasetCard";
import { type DatasetSort, SORT_LABELS, filterDatasets } from "@/features/datasets/dataset-list";
import { formatBytes } from "@/features/datasets/format";
import { ImportDialog } from "@/features/datasets/ImportDialog";
import { UploadZone } from "@/features/datasets/UploadZone";
import { useReadyNotice } from "@/features/datasets/useReadyNotice";
import { EmptyState, Page, PageHeader } from "@/features/shell/page";
import { Pager } from "@/features/shell/Pager";

export { formatBytes };

const PAGE_SIZE = 24;
/** The API's largest page: search and sort run over this many datasets in the browser. */
const LOADED = 200;

export function DatasetsPage() {
  const { workspace, role } = useWorkspace();
  const canWrite = atLeast(role, "member");
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<DatasetSort>("recent");
  const datasets = useQuery({
    queryKey: ["datasets", workspace?.id, "list"],
    queryFn: () => api<ApiPage<Dataset>>(`/api/v1/datasets?limit=${LOADED}`),
    enabled: !!workspace,
    // Uploads finish in the background: poll while anything is still being processed.
    refetchInterval: (q) =>
      q.state.data?.items.some((d) => d.status === "processing" || d.status === "uploaded") ? 2000 : false,
  });
  const all = datasets.data?.items;
  useReadyNotice(all);
  const total = datasets.data?.total ?? 0;
  const shown = useMemo(() => filterDatasets(all ?? [], query, sort), [all, query, sort]);
  const page = shown.slice(offset, offset + PAGE_SIZE);
  const update = (next: () => void) => {
    next();
    setOffset(0);
  };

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
      ) : !all || all.length === 0 ? (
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
          <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-center">
            <div className="relative flex-1">
              <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input
                type="search"
                value={query}
                onChange={(event) => update(() => setQuery(event.target.value))}
                placeholder="Search datasets by name or file"
                aria-label="Search datasets"
                className="pl-8"
              />
            </div>
            <Select value={sort} onValueChange={(value) => update(() => setSort(value as DatasetSort))}>
              <SelectTrigger className="sm:w-44" aria-label="Sort datasets">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(Object.keys(SORT_LABELS) as DatasetSort[]).map((key) => (
                  <SelectItem key={key} value={key}>
                    {SORT_LABELS[key]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {total > all.length && (
            <p className="mb-3 text-xs text-muted-foreground">
              Search and sort cover the {all.length.toLocaleString()} most recently added of {total.toLocaleString()} datasets.
            </p>
          )}
          {shown.length === 0 ? (
            <EmptyState title="No matching datasets" description={`Nothing matches “${query.trim()}”. Try another name.`} />
          ) : (
            <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {page.map((d) => (
                <li key={d.id}>
                  <DatasetCard dataset={d} />
                </li>
              ))}
            </ul>
          )}
          <Pager label="Datasets" offset={offset} limit={PAGE_SIZE} count={page.length} total={shown.length} onChange={setOffset} />
        </>
      )}
    </Page>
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
