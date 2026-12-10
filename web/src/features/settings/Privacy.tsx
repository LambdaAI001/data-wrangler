/** Workspace privacy: what Bella masks, and how much it masked in the last 30 days. */
import { useQuery } from "@tanstack/react-query";
import { CheckIcon, MessagesSquareIcon, ShieldCheckIcon, XIcon } from "lucide-react";

import { api } from "@/api/client";
import type { PrivacyStats, Workspace } from "@/api/types";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { entityLabel, usePrivacyPolicy } from "@/features/privacy/policy";
import { SmallGroups } from "@/features/settings/SmallGroups";

const DAYS = 30;

export function Privacy({ workspace, isOwner }: { workspace: Workspace; isOwner: boolean }) {
  const workspaceId = workspace.id;
  const policy = usePrivacyPolicy();
  const stats = useQuery({
    queryKey: ["privacy-stats", workspaceId, DAYS],
    queryFn: () => api<PrivacyStats>(`/api/v1/privacy/stats?days=${DAYS}`),
  });
  const error = policy.error ?? stats.error;
  if (error) return <ErrorNotice error={error} />;

  const byType = Object.entries(stats.data?.by_type ?? {});
  const largest = Math.max(1, ...byType.map(([, count]) => count));

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-3">
        <Tile icon={ShieldCheckIcon} label="Protection" value={policy.data ? (policy.data.enabled ? "On" : "Off") : null}>
          {policy.data?.engine ?? "Presidio"}, running on Britam&apos;s servers
        </Tile>
        <Tile icon={MessagesSquareIcon} label="Answers protected" value={stats.data?.answers_protected.toLocaleString() ?? null}>
          Last {DAYS} days
        </Tile>
        <Tile icon={ShieldCheckIcon} label="Values masked" value={stats.data?.values_masked.toLocaleString() ?? null}>
          Never sent to the AI model
        </Tile>
      </div>

      <div className="grid gap-3 lg:grid-cols-2">
        <section className="rounded-xl border bg-card p-4" aria-labelledby="masked-by-type">
          <h2 id="masked-by-type" className="text-sm font-semibold">
            Masked by type
          </h2>
          <p className="mb-3 text-xs text-muted-foreground">Distinct values per answer, last {DAYS} days.</p>
          {stats.isPending ? (
            <Skeleton className="h-32 w-full" />
          ) : byType.length === 0 ? (
            <p className="text-sm text-muted-foreground">Nothing masked yet.</p>
          ) : (
            <ul className="m-0 list-none space-y-2 p-0">
              {byType.map(([type, count]) => (
                <li key={type} className="text-sm">
                  <div className="mb-1 flex justify-between gap-2">
                    <span>{entityLabel(policy.data, type)}</span>
                    <span className="font-medium tabular-nums">{count.toLocaleString()}</span>
                  </div>
                  <Progress
                    value={(count / largest) * 100}
                    aria-label={`${entityLabel(policy.data, type)}: ${count}`}
                    className="h-1.5 *:data-[slot=progress-indicator]:bg-emerald-600 dark:*:data-[slot=progress-indicator]:bg-emerald-400"
                  />
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="rounded-xl border bg-card p-4" aria-labelledby="privacy-policy">
          <h2 id="privacy-policy" className="text-sm font-semibold">
            What Bella masks
          </h2>
          <p className="mb-3 text-xs text-muted-foreground">
            Masked in everything sent to the AI model: questions, data samples and code output.
          </p>
          {policy.data ? (
            <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
              <ul className="m-0 list-none space-y-1 p-0 text-sm">
                {policy.data.masked.map((entity) => (
                  <li key={entity.type} className="flex items-baseline gap-2">
                    <CheckIcon className="size-3.5 shrink-0 translate-y-0.5 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                    <span>{entity.label}</span>
                    <span className="truncate text-xs text-muted-foreground">e.g. {entity.example}</span>
                  </li>
                ))}
              </ul>
              <div>
                <h3 className="mb-1 text-xs font-medium text-muted-foreground">Kept for analysis</h3>
                <ul className="m-0 list-none space-y-1 p-0 text-sm text-muted-foreground">
                  {policy.data.not_masked.map((item) => (
                    <li key={item} className="flex items-center gap-2">
                      <XIcon className="size-3.5 shrink-0" aria-hidden="true" />
                      {item}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          ) : (
            <Skeleton className="h-40 w-full" />
          )}
        </section>
      </div>

      {policy.data?.enabled !== false && (
        <SmallGroups
          key={`${workspace.id}:${workspace.min_group_size}`}
          workspace={workspace}
          fallback={policy.data?.min_group_size_default}
          isOwner={isOwner}
        />
      )}
    </div>
  );
}

function Tile({
  icon: Icon,
  label,
  value,
  children,
}: {
  icon: typeof ShieldCheckIcon;
  label: string;
  value: string | null;
  children: React.ReactNode;
}) {
  return (
    <div className="rounded-xl border bg-card p-4">
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <Icon className="size-4 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
        {label}
      </div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">
        {value ?? <Skeleton className="mt-1 h-7 w-16" />}
      </div>
      <p className="text-xs text-muted-foreground">{children}</p>
    </div>
  );
}
