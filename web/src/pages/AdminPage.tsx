import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { PencilIcon, SearchIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { api } from "../api/client";
import type { AdminUser, AdminWorkspace, Page as ApiPage } from "../api/types";
import { useSession } from "../auth";
import { ErrorNotice } from "../components/ErrorNotice";
import { Button } from "@/components/ui/button";
import { InputGroup, InputGroupAddon, InputGroupInput } from "@/components/ui/input-group";
import { Progress } from "@/components/ui/progress";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { BudgetDialog } from "@/features/settings/BudgetDialog";
import { budgetState, compactNumber } from "@/features/settings/Usage";
import { Forbidden, Page, PageHeader } from "@/features/shell/page";
import { Pager } from "@/features/shell/Pager";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 25;

/** `value`, updated only after it has stopped changing for `delay` ms. */
export function useDebounced<T>(value: T, delay = 300): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

/** Platform administration: every workspace and user (needs the bella-admin role). */
export function AdminPage() {
  const { isPlatformAdmin } = useSession();
  const [search, setSearch] = useState("");
  const term = useDebounced(search.trim());

  if (!isPlatformAdmin) return <Forbidden>This page needs the platform administrator role.</Forbidden>;

  return (
    <Page>
      <PageHeader
        title="Platform admin"
        description="Every workspace and user on this Bella installation."
        actions={
          <InputGroup className="w-full sm:w-72">
            <InputGroupAddon>
              <SearchIcon />
            </InputGroupAddon>
            <InputGroupInput
              type="search"
              placeholder="Search workspaces and users"
              aria-label="Search workspaces and users"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              maxLength={100}
            />
          </InputGroup>
        }
      />
      <Tabs defaultValue="workspaces">
        <TabsList className="mb-4">
          <TabsTrigger value="workspaces">Workspaces</TabsTrigger>
          <TabsTrigger value="users">Users</TabsTrigger>
        </TabsList>
        <TabsContent value="workspaces">
          <WorkspacesTable search={term} />
        </TabsContent>
        <TabsContent value="users">
          <UsersTable search={term} />
        </TabsContent>
      </Tabs>
    </Page>
  );
}

function searchParam(search: string): string {
  return search ? `&search=${encodeURIComponent(search)}` : "";
}

function WorkspacesTable({ search }: { search: string }) {
  const queryClient = useQueryClient();
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [search]);
  const workspaces = useQuery({
    queryKey: ["admin", "workspaces", search, offset],
    queryFn: () =>
      api<ApiPage<AdminWorkspace>>(`/api/v1/admin/workspaces?limit=${PAGE_SIZE}&offset=${offset}${searchParam(search)}`),
    placeholderData: keepPreviousData,
  });

  async function saveBudget(workspace: AdminWorkspace, budget: number | null) {
    await api(`/api/v1/admin/workspaces/${workspace.id}/budget`, {
      method: "PUT",
      body: JSON.stringify({ monthly_token_budget: budget }),
    });
    toast.success(budget === null ? `Budget removed for ${workspace.name}` : `Budget set for ${workspace.name}`, {
      description: budget === null ? undefined : `${budget.toLocaleString()} tokens a month.`,
    });
    void queryClient.invalidateQueries({ queryKey: ["admin", "workspaces"] });
  }

  const items = workspaces.data?.items ?? [];
  return (
    <section aria-label="Workspaces">
      <ErrorNotice error={workspaces.error} />
      <div className="rounded-xl border bg-card">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="pl-4">Workspace</TableHead>
              <TableHead className="text-right">Members</TableHead>
              <TableHead className="text-right">Datasets</TableHead>
              <TableHead className="min-w-48">Tokens this month</TableHead>
              <TableHead className="pr-4 text-right">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody className="tabular-nums">
            {workspaces.isPending ? (
              <SkeletonRows columns={5} />
            ) : items.length === 0 ? (
              <EmptyRow columns={5} text={search ? `No workspaces match "${search}".` : "No workspaces."} />
            ) : (
              items.map((w) => {
                const state = budgetState(w.tokens_this_month, w.monthly_token_budget);
                return (
                  <TableRow key={w.id}>
                    <TableCell className="pl-4">
                      <p className="font-medium">{w.name}</p>
                      {w.owner_email && <p className="text-xs text-muted-foreground">Owner: {w.owner_email}</p>}
                      <p className="text-xs text-muted-foreground">
                        Created {new Date(w.created_at).toLocaleDateString()} ·{" "}
                        <span title={w.id}>
                          ID <code className="font-mono">{w.id.slice(0, 8)}</code>
                        </span>
                      </p>
                    </TableCell>
                    <TableCell className="text-right">{w.members.toLocaleString()}</TableCell>
                    <TableCell className="text-right">{w.datasets.toLocaleString()}</TableCell>
                    <TableCell>
                      <p className="text-sm">
                        {compactNumber(w.tokens_this_month)}
                        <span className="text-muted-foreground">
                          {w.monthly_token_budget !== null ? ` / ${compactNumber(w.monthly_token_budget)}` : " · no budget"}
                        </span>
                      </p>
                      {state && (
                        <Progress
                          value={state.percent}
                          aria-label={`${state.percent}% of budget used`}
                          className={cn(
                            "mt-1 h-1.5 w-40",
                            state.level === "over" && "*:data-[slot=progress-indicator]:bg-destructive",
                            state.level === "warning" && "*:data-[slot=progress-indicator]:bg-chart-3",
                          )}
                        />
                      )}
                    </TableCell>
                    <TableCell className="pr-4 text-right">
                      <BudgetDialog
                        workspaceName={w.name}
                        current={w.monthly_token_budget}
                        onSave={(budget) => saveBudget(w, budget)}
                        trigger={
                          <Button variant="ghost" size="sm" aria-label={`Edit budget for ${w.name}`}>
                            <PencilIcon data-icon="inline-start" />
                            Budget
                          </Button>
                        }
                      />
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </div>
      <Pager label="Workspaces" offset={offset} limit={PAGE_SIZE} count={items.length} total={workspaces.data?.total ?? 0} onChange={setOffset} />
    </section>
  );
}

function UsersTable({ search }: { search: string }) {
  const [offset, setOffset] = useState(0);
  useEffect(() => setOffset(0), [search]);
  const users = useQuery({
    queryKey: ["admin", "users", search, offset],
    queryFn: () => api<ApiPage<AdminUser>>(`/api/v1/admin/users?limit=${PAGE_SIZE}&offset=${offset}${searchParam(search)}`),
    placeholderData: keepPreviousData,
  });
  const items = users.data?.items ?? [];
  return (
    <section aria-label="Users">
      <ErrorNotice error={users.error} />
      <div className="rounded-xl border bg-card">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="pl-4">Name</TableHead>
              <TableHead>Email</TableHead>
              <TableHead className="text-right">Workspaces</TableHead>
              <TableHead className="pr-4 text-right">Joined</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody className="tabular-nums">
            {users.isPending ? (
              <SkeletonRows columns={4} />
            ) : items.length === 0 ? (
              <EmptyRow columns={4} text={search ? `No users match "${search}".` : "No users."} />
            ) : (
              items.map((u) => (
                <TableRow key={u.id}>
                  <TableCell className="pl-4 font-medium">{u.name ?? "–"}</TableCell>
                  <TableCell className="text-muted-foreground">{u.email ?? "–"}</TableCell>
                  <TableCell className="text-right">{u.workspaces.toLocaleString()}</TableCell>
                  <TableCell className="pr-4 text-right">{new Date(u.created_at).toLocaleDateString()}</TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </div>
      <Pager label="Users" offset={offset} limit={PAGE_SIZE} count={items.length} total={users.data?.total ?? 0} onChange={setOffset} />
    </section>
  );
}

function SkeletonRows({ columns }: { columns: number }) {
  return (
    <>
      {[0, 1, 2, 3].map((row) => (
        <TableRow key={row}>
          {Array.from({ length: columns }, (_, col) => (
            <TableCell key={col} className={col === 0 ? "pl-4" : undefined}>
              <Skeleton className="h-4 w-full max-w-32" />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  );
}

function EmptyRow({ columns, text }: { columns: number; text: string }) {
  return (
    <TableRow>
      <TableCell colSpan={columns} className="py-10 text-center text-muted-foreground">
        {text}
      </TableCell>
    </TableRow>
  );
}
