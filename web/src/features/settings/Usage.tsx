import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CoinsIcon, GaugeIcon, MessageSquareTextIcon, PencilIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { api } from "../../api/client";
import type { Member, UsageReport, UsageRow } from "../../api/types";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import { cn } from "@/lib/utils";
import { BudgetDialog } from "./BudgetDialog";

type GroupBy = "day" | "user" | "model";

/** Compact token counts: 950, 12.4K, 3.1M. */
export function compactNumber(value: number): string {
  return new Intl.NumberFormat(undefined, { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

export function formatCost(cost: string | null): string {
  if (cost === null) return "–";
  const value = Number(cost);
  return value < 0.01 && value > 0 ? `$${value.toFixed(4)}` : `$${value.toFixed(2)}`;
}

export interface BudgetState {
  /** 0..100 for the progress bar. */
  percent: number;
  level: "ok" | "warning" | "over";
}

export function budgetState(used: number, budget: number | null): BudgetState | null {
  if (budget === null) return null;
  const share = budget === 0 ? (used > 0 ? Infinity : 0) : used / budget;
  return {
    percent: Math.min(100, Math.round(share * 100)),
    level: share >= 1 ? "over" : share >= 0.8 ? "warning" : "ok",
  };
}

/** A readable label for a usage group key. */
function groupLabel(groupBy: GroupBy, key: string | null, members: Member[] | undefined): string {
  if (key === null) return groupBy === "model" ? "Unknown model" : "–";
  if (groupBy === "day") {
    return new Date(`${key}T00:00:00Z`).toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  }
  if (groupBy === "user") {
    const member = members?.find((m) => m.user_id === key);
    return member?.name ?? member?.email ?? `Former member ${key.slice(0, 8)}`;
  }
  return key;
}

interface UsageProps {
  workspaceId: string;
  workspaceName: string;
  isOwner: boolean;
}

export function Usage({ workspaceId, workspaceName, isOwner }: UsageProps) {
  const queryClient = useQueryClient();
  const [groupBy, setGroupBy] = useState<GroupBy>("day");
  const usage = useQuery({
    queryKey: ["usage", workspaceId, groupBy],
    queryFn: () => api<UsageReport>(`/api/v1/workspaces/${workspaceId}/usage?group_by=${groupBy}`),
  });
  const members = useQuery({
    queryKey: ["members", workspaceId],
    queryFn: () => api<Member[]>(`/api/v1/workspaces/${workspaceId}/members`),
    enabled: groupBy === "user",
  });
  const report = usage.data;
  const budget = report ? budgetState(report.used_this_month, report.monthly_token_budget) : null;

  async function saveBudget(value: number | null) {
    await api(`/api/v1/workspaces/${workspaceId}`, {
      method: "PATCH",
      body: JSON.stringify({ monthly_token_budget: value }),
    });
    toast.success(value === null ? "Budget removed" : "Budget set", {
      description: value === null ? undefined : `${value.toLocaleString()} tokens a month.`,
    });
    void queryClient.invalidateQueries({ queryKey: ["usage", workspaceId] });
    void queryClient.invalidateQueries({ queryKey: ["me"] });
  }

  return (
    <div className="space-y-6">
      <ErrorNotice error={usage.error} />
      <div className="grid gap-3 lg:grid-cols-[1.4fr_1fr_1fr]">
        <section className="rounded-xl border bg-card p-4" aria-labelledby="budget-title">
          <div className="flex items-start justify-between gap-2">
            <h3 id="budget-title" className="flex items-center gap-2 text-sm text-muted-foreground">
              <GaugeIcon className="size-4" aria-hidden="true" />
              This month
            </h3>
            {isOwner && report && (
              <BudgetDialog
                workspaceName={workspaceName}
                current={report.monthly_token_budget}
                onSave={saveBudget}
                trigger={
                  <Button variant="ghost" size="sm" className="-mt-1 -mr-2">
                    <PencilIcon data-icon="inline-start" />
                    {report.monthly_token_budget === null ? "Set budget" : "Edit budget"}
                  </Button>
                }
              />
            )}
          </div>
          {report ? (
            <>
              <p className="mt-1.5 text-2xl font-semibold tracking-tight tabular-nums">
                {report.used_this_month.toLocaleString()}
                <span className="ml-1 text-sm font-normal text-muted-foreground">
                  {report.monthly_token_budget !== null
                    ? `of ${report.monthly_token_budget.toLocaleString()} tokens`
                    : "tokens"}
                </span>
              </p>
              {budget ? (
                <div className="mt-3 space-y-1.5">
                  <Progress
                    value={budget.percent}
                    aria-label={`${budget.percent}% of the monthly budget used`}
                    className={cn(
                      "h-2",
                      budget.level === "warning" && "*:data-[slot=progress-indicator]:bg-chart-3",
                      budget.level === "over" && "*:data-[slot=progress-indicator]:bg-destructive",
                    )}
                  />
                  <p className={cn("text-xs", budget.level === "over" ? "text-destructive" : "text-muted-foreground")}>
                    {budget.level === "over"
                      ? "Budget used up: new questions are blocked until next month."
                      : `${budget.percent}% of the monthly budget used.`}
                  </p>
                </div>
              ) : (
                <p className="mt-3 text-xs text-muted-foreground">
                  No monthly budget{isOwner ? "." : ". Owners can set one."}
                </p>
              )}
            </>
          ) : (
            <Skeleton className="mt-2 h-14 w-full" />
          )}
        </section>
        <Stat icon={MessageSquareTextIcon} label="Answers" value={report ? report.total.answers.toLocaleString() : null} hint="In the period below" />
        <Stat
          icon={CoinsIcon}
          label="Estimated cost"
          value={report ? (report.total.cost_usd === null ? "Not priced" : formatCost(report.total.cost_usd)) : null}
          hint={report ? costHint(report.total.cost_usd, report.total.unpriced_answers) : "At list prices"}
        />
      </div>

      <section className="rounded-xl border bg-card" aria-labelledby="usage-chart-title">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
          <div>
            <h3 id="usage-chart-title" className="text-sm font-semibold">Tokens used</h3>
            {report && (
              <p className="text-xs text-muted-foreground">
                {new Date(`${report.start}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC" })} –{" "}
                {new Date(`${report.end}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC" })} (UTC)
              </p>
            )}
          </div>
          <ToggleGroup
            type="single"
            variant="outline"
            size="sm"
            value={groupBy}
            onValueChange={(v) => v && setGroupBy(v as GroupBy)}
            aria-label="Group usage by"
          >
            <ToggleGroupItem value="day">Day</ToggleGroupItem>
            <ToggleGroupItem value="user">Person</ToggleGroupItem>
            <ToggleGroupItem value="model">Model</ToggleGroupItem>
          </ToggleGroup>
        </div>
        <div className="p-4">
          {!report ? (
            <Skeleton className="h-48 w-full" />
          ) : report.groups.length === 0 ? (
            <p className="py-10 text-center text-sm text-muted-foreground">No answers in this period yet.</p>
          ) : groupBy === "day" ? (
            <ColumnChart rows={report.groups} label={(k) => groupLabel("day", k, undefined)} />
          ) : (
            <BarList rows={report.groups} label={(k) => groupLabel(groupBy, k, members.data)} />
          )}
          {report && report.groups.length > 0 && <Legend />}
        </div>
        {report && report.groups.length > 0 && (
          <UsageTable rows={report.groups} label={(k) => groupLabel(groupBy, k, members.data)} groupBy={groupBy} />
        )}
      </section>
    </div>
  );
}

/** Why the cost is missing or partial: prices are server settings, set per model. */
export function costHint(cost: string | null, unpriced: number): string {
  if (unpriced === 0) return "At list prices";
  const answers = unpriced === 1 ? "1 answer" : `${unpriced.toLocaleString("en-US")} answers`;
  const where = "A platform admin sets model prices on the server (BELLA_LLM_PRICES).";
  return cost === null
    ? `No price is set for the model used, so cost can't be estimated. ${where}`
    : `Leaves out ${answers} whose model has no price set. ${where}`;
}

function Stat({ icon: Icon, label, value, hint }: { icon: typeof CoinsIcon; label: string; value: string | null; hint: string }) {
  return (
    <div className="rounded-xl border bg-card p-4">
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <Icon className="size-4" aria-hidden="true" />
        {label}
      </p>
      {value === null ? <Skeleton className="mt-2 h-8 w-24" /> : <p className="mt-1.5 text-2xl font-semibold tracking-tight tabular-nums">{value}</p>}
      <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

function Legend() {
  return (
    <div className="mt-3 flex gap-4 text-xs text-muted-foreground" aria-hidden="true">
      <span className="flex items-center gap-1.5">
        <span className="size-2.5 rounded-sm bg-chart-1" />
        Tokens in
      </span>
      <span className="flex items-center gap-1.5">
        <span className="size-2.5 rounded-sm bg-chart-2" />
        Tokens out
      </span>
    </div>
  );
}

const total = (row: UsageRow) => row.prompt_tokens + row.completion_tokens;
const describe = (name: string, row: UsageRow) =>
  `${name}: ${row.prompt_tokens.toLocaleString()} tokens in, ${row.completion_tokens.toLocaleString()} tokens out, ${row.answers} answers`;

/** Stacked columns per day (tokens in below tokens out). */
function ColumnChart({ rows, label }: { rows: UsageRow[]; label: (key: string | null) => string }) {
  const max = Math.max(1, ...rows.map(total));
  return (
    <div className="overflow-x-auto">
      <ul className="flex h-48 min-w-full items-end gap-1 border-b" role="list" aria-label="Tokens per day">
        {rows.map((row) => {
          const name = label(row.key);
          return (
            <li key={row.key ?? "none"} className="group relative flex h-full min-w-5 flex-1 flex-col justify-end" title={describe(name, row)}>
              <span className="sr-only">{describe(name, row)}</span>
              <span className="pointer-events-none absolute -top-1 left-1/2 z-10 hidden -translate-x-1/2 -translate-y-full rounded-md border bg-popover px-2 py-1 text-xs whitespace-nowrap text-popover-foreground shadow-md group-hover:block" aria-hidden="true">
                <span className="font-medium">{name}</span> · {compactNumber(total(row))} tokens
              </span>
              <span className="mx-auto w-full max-w-12 rounded-t-sm bg-chart-2 transition-opacity group-hover:opacity-80" style={{ height: `${(row.completion_tokens / max) * 100}%` }} />
              <span className="mx-auto w-full max-w-12 bg-chart-1 transition-opacity group-hover:opacity-80" style={{ height: `${(row.prompt_tokens / max) * 100}%` }} />
            </li>
          );
        })}
      </ul>
      <div className={cn("mt-1.5 flex text-[0.7rem] text-muted-foreground tabular-nums", rows.length > 1 ? "justify-between" : "justify-center")} aria-hidden="true">
        <span>{label(rows[0]?.key ?? null)}</span>
        {rows.length > 1 && <span>{label(rows.at(-1)?.key ?? null)}</span>}
      </div>
    </div>
  );
}

/** Horizontal stacked bars per person or model, largest first. */
function BarList({ rows, label }: { rows: UsageRow[]; label: (key: string | null) => string }) {
  const sorted = [...rows].sort((a, b) => total(b) - total(a));
  const max = Math.max(1, ...sorted.map(total));
  return (
    <ul className="space-y-3">
      {sorted.map((row) => {
        const name = label(row.key);
        return (
          <li key={row.key ?? "none"} className="space-y-1">
            <div className="flex items-baseline justify-between gap-2 text-sm">
              <span className="truncate">{name}</span>
              <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{compactNumber(total(row))} tokens</span>
            </div>
            <div className="flex h-2.5 overflow-hidden rounded-full bg-muted" role="img" aria-label={describe(name, row)}>
              <span className="h-full bg-chart-1" style={{ width: `${(row.prompt_tokens / max) * 100}%` }} />
              <span className="h-full bg-chart-2" style={{ width: `${(row.completion_tokens / max) * 100}%` }} />
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function UsageTable({ rows, label, groupBy }: { rows: UsageRow[]; label: (key: string | null) => string; groupBy: GroupBy }) {
  return (
    <div className="overflow-x-auto border-t">
      <table className="w-full text-sm">
        <caption className="sr-only">Usage by {groupBy}</caption>
        <thead className="text-xs text-muted-foreground">
          <tr className="border-b">
            <th scope="col" className="px-4 py-2 text-left font-medium capitalize">{groupBy === "user" ? "Person" : groupBy}</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Answers</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Tokens in</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Tokens out</th>
            <th scope="col" className="px-4 py-2 text-right font-medium">Est. cost</th>
          </tr>
        </thead>
        <tbody className="divide-y tabular-nums">
          {rows.map((g) => (
            <tr key={g.key ?? "none"} className="hover:bg-muted/40">
              <td className="px-4 py-2 whitespace-nowrap">{label(g.key)}</td>
              <td className="px-4 py-2 text-right">{g.answers.toLocaleString()}</td>
              <td className="px-4 py-2 text-right">{g.prompt_tokens.toLocaleString()}</td>
              <td className="px-4 py-2 text-right">{g.completion_tokens.toLocaleString()}</td>
              <td className="px-4 py-2 text-right">{g.cost_usd !== null ? formatCost(g.cost_usd) : "No price set"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
