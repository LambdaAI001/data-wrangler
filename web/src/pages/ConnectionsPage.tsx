import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2Icon,
  CircleAlertIcon,
  PencilIcon,
  PlugZapIcon,
  PlusIcon,
  ShieldCheckIcon,
  Trash2Icon,
} from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { api } from "../api/client";
import type { Connection } from "../api/types";
import { describeError, ErrorNotice } from "../components/ErrorNotice";
import { atLeast, useWorkspace } from "../hooks";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { ConnectionDialog } from "@/features/connections/ConnectionDialog";
import { KindLogo, kindMeta } from "@/features/connections/kinds";
import { ConfirmDialog } from "@/features/shell/ConfirmDialog";
import { EmptyState, Page, PageHeader } from "@/features/shell/page";

type TestState = { state: "testing" } | { state: "ok" } | { state: "error"; message: string };

export function ConnectionsPage() {
  const { workspace, role } = useWorkspace();
  const canManage = atLeast(role, "admin");
  const queryClient = useQueryClient();
  const connections = useQuery({
    queryKey: ["connections", workspace?.id],
    queryFn: () => api<Connection[]>("/api/v1/connections"),
    enabled: !!workspace,
  });
  const [tests, setTests] = useState<Record<string, TestState>>({});

  async function test(connection: Connection) {
    setTests((t) => ({ ...t, [connection.id]: { state: "testing" } }));
    try {
      await api(`/api/v1/connections/${connection.id}/test`, { method: "POST" });
      setTests((t) => ({ ...t, [connection.id]: { state: "ok" } }));
      toast.success(`Connected to ${connection.name}`);
    } catch (error) {
      const { message } = describeError(error);
      setTests((t) => ({ ...t, [connection.id]: { state: "error", message } }));
      toast.error(`Couldn't connect to ${connection.name}`, { description: message });
    }
  }

  async function remove(connection: Connection) {
    await api(`/api/v1/connections/${connection.id}`, { method: "DELETE" });
    toast.success(`Deleted ${connection.name}`);
    void queryClient.invalidateQueries({ queryKey: ["connections"] });
  }

  const addButton = (
    <ConnectionDialog
      connection={null}
      trigger={
        <Button>
          <PlusIcon data-icon="inline-start" />
          Add connection
        </Button>
      }
    />
  );

  return (
    <Page>
      <PageHeader
        title="Database connections"
        description="Import query results from your databases as datasets."
        actions={canManage ? addButton : undefined}
      />
      <div className="mb-6 flex gap-3 rounded-xl border border-primary/20 bg-primary/5 p-4 text-sm">
        <ShieldCheckIcon className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
        <p className="text-pretty">
          Use an account with read-only rights; Bella also runs imports in read-only transactions
          where the database allows.
        </p>
      </div>
      <ErrorNotice error={connections.error} />

      {connections.isPending ? (
        <div className="space-y-3" aria-label="Loading connections">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-20 rounded-xl" />
          ))}
        </div>
      ) : connections.data?.length === 0 ? (
        <EmptyState
          title="No connections yet"
          description={
            canManage
              ? "Connect PostgreSQL, MySQL or SQL Server to import query results as datasets."
              : "A workspace admin can connect a database here."
          }
          action={canManage ? addButton : undefined}
        />
      ) : (
        <ul className="space-y-3">
          {connections.data?.map((c) => (
            <li key={c.id} className="flex flex-col gap-3 rounded-xl border bg-card p-4 sm:flex-row sm:items-center">
              <div className="flex min-w-0 flex-1 items-center gap-3">
                <KindLogo kind={c.kind} />
                <div className="min-w-0">
                  <p className="truncate font-medium">{c.name}</p>
                  <p className="truncate text-xs text-muted-foreground">
                    {kindMeta(c.kind).label} ·{" "}
                    <span className="font-mono">
                      {c.username}@{c.host}:{c.port}/{c.database}
                    </span>
                  </p>
                  <TestStatus test={tests[c.id]} />
                </div>
              </div>
              {canManage && (
                <div className="flex shrink-0 flex-wrap gap-2">
                  <Button variant="outline" size="sm" onClick={() => void test(c)} disabled={tests[c.id]?.state === "testing"}>
                    {tests[c.id]?.state === "testing" ? <Spinner /> : <PlugZapIcon data-icon="inline-start" />}
                    Test
                  </Button>
                  <ConnectionDialog
                    connection={c}
                    trigger={
                      <Button variant="outline" size="sm" aria-label={`Edit ${c.name}`}>
                        <PencilIcon data-icon="inline-start" />
                        Edit
                      </Button>
                    }
                  />
                  <ConfirmDialog
                    trigger={
                      <Button variant="destructive" size="sm" aria-label={`Delete ${c.name}`}>
                        <Trash2Icon data-icon="inline-start" />
                        Delete
                      </Button>
                    }
                    title={`Delete ${c.name}?`}
                    description="Datasets already imported from it stay, but they can no longer be refreshed."
                    confirmLabel="Delete connection"
                    onConfirm={() => remove(c)}
                  />
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </Page>
  );
}

function TestStatus({ test }: { test: TestState | undefined }) {
  if (!test) return null;
  return (
    <p className="mt-1 flex items-center gap-1.5 text-xs" role="status" aria-live="polite">
      {test.state === "testing" && <span className="text-muted-foreground">Testing connection…</span>}
      {test.state === "ok" && (
        <>
          <CheckCircle2Icon className="size-3.5 text-chart-4" aria-hidden="true" />
          <span>Connected</span>
        </>
      )}
      {test.state === "error" && (
        <>
          <CircleAlertIcon className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />
          <span className="line-clamp-2 text-destructive">{test.message}</span>
        </>
      )}
    </p>
  );
}
