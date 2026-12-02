import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { HistoryIcon } from "lucide-react";

import { api } from "../../api/client";
import type { AuditEvent, Member } from "../../api/types";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { relativeTime } from "../datasets/format";

export const AUDIT_PAGE_SIZE = 50;

/**
 * The "before" cursor for the next page: the oldest event's time, or undefined when the last
 * page came back short (nothing older).
 */
export function nextAuditCursor(lastPage: AuditEvent[], limit: number = AUDIT_PAGE_SIZE): string | undefined {
  if (lastPage.length < limit) return undefined;
  return lastPage.at(-1)?.created_at;
}

/** "dataset.deleted" -> "Dataset deleted". */
export function humanizeAction(action: string): string {
  const text = action.replace(/[._]/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function detailText(value: unknown): string {
  if (value === null || value === undefined) return "–";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

export function Audit({ workspaceId }: { workspaceId: string }) {
  const events = useInfiniteQuery({
    queryKey: ["audit", workspaceId],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => {
      const before = pageParam ? `&before=${encodeURIComponent(pageParam)}` : "";
      return api<AuditEvent[]>(`/api/v1/workspaces/${workspaceId}/audit-events?limit=${AUDIT_PAGE_SIZE}${before}`);
    },
    getNextPageParam: (lastPage) => nextAuditCursor(lastPage),
  });
  const members = useQuery({
    queryKey: ["members", workspaceId],
    queryFn: () => api<Member[]>(`/api/v1/workspaces/${workspaceId}/members`),
  });
  const actor = (id: string | null) => {
    if (!id) return "System";
    const m = members.data?.find((x) => x.user_id === id);
    return m?.name ?? m?.email ?? `User ${id.slice(0, 8)}`;
  };
  const all = events.data?.pages.flat() ?? [];

  return (
    <div className="space-y-3">
      <ErrorNotice error={events.error} />
      <div className="overflow-hidden rounded-xl border bg-card">
        {events.isPending ? (
          <ul className="divide-y">
            {[0, 1, 2, 3].map((i) => (
              <li key={i} className="space-y-1.5 px-4 py-3">
                <Skeleton className="h-3.5 w-48" />
                <Skeleton className="h-3 w-72 max-w-full" />
              </li>
            ))}
          </ul>
        ) : all.length === 0 ? (
          <div className="flex flex-col items-center gap-2 px-4 py-12 text-center text-sm text-muted-foreground">
            <HistoryIcon className="size-6" aria-hidden="true" />
            No activity recorded yet.
          </div>
        ) : (
          <ol className="divide-y" aria-label="Audit events, newest first">
            {all.map((e) => {
              const details = Object.entries(e.details ?? {});
              return (
                <li key={e.id} className="grid gap-1 px-4 py-3 sm:grid-cols-[10rem_1fr] sm:gap-4">
                  <time
                    dateTime={e.created_at}
                    title={new Date(e.created_at).toLocaleString()}
                    className="text-xs text-muted-foreground tabular-nums sm:pt-0.5"
                  >
                    {relativeTime(e.created_at)}
                    <span className="block text-[0.7rem]">{new Date(e.created_at).toLocaleString()}</span>
                  </time>
                  <div className="min-w-0 space-y-1">
                    <p className="text-sm">
                      <span className="font-medium">{humanizeAction(e.action)}</span>
                      <span className="text-muted-foreground"> by {actor(e.actor_id)}</span>
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {e.resource_type}
                      {e.resource_id && <code className="ml-1 font-mono">{e.resource_id.slice(0, 8)}</code>}
                    </p>
                    {details.length > 0 && (
                      <dl className="flex flex-wrap gap-1.5 pt-0.5">
                        {details.map(([key, value]) => (
                          <div key={key} className="flex max-w-full min-w-0 items-baseline gap-1 rounded-md bg-muted px-1.5 py-0.5 text-[0.7rem]">
                            <dt className="text-muted-foreground">{key}</dt>
                            <dd className="truncate font-mono">{detailText(value)}</dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
        )}
      </div>
      {events.hasNextPage && (
        <div className="flex justify-center">
          <Button variant="outline" onClick={() => void events.fetchNextPage()} disabled={events.isFetchingNextPage}>
            {events.isFetchingNextPage && <Spinner />}
            Load older events
          </Button>
        </div>
      )}
      {!events.hasNextPage && all.length > 0 && (
        <p className="text-center text-xs text-muted-foreground">That's everything.</p>
      )}
    </div>
  );
}
