import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { DatabaseIcon, DatabaseZapIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";

import { api } from "../../api/client";
import type { Connection, Dataset } from "../../api/types";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Spinner } from "@/components/ui/spinner";
import { isMac } from "../shell/AppSidebar";
import { kindMeta } from "../connections/kinds";

/** Import a read-only query's result from a saved connection as a dataset. */
export function ImportDialog({ workspaceId }: { workspaceId: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline">
          <DatabaseZapIcon data-icon="inline-start" />
          Import from database
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-2xl">
        {open && <ImportForm workspaceId={workspaceId} onDone={() => setOpen(false)} />}
      </DialogContent>
    </Dialog>
  );
}

function ImportForm({ workspaceId, onDone }: { workspaceId: string; onDone: () => void }) {
  const queryClient = useQueryClient();
  const connections = useQuery({
    queryKey: ["connections", workspaceId],
    queryFn: () => api<Connection[]>("/api/v1/connections"),
  });
  const [connectionId, setConnectionId] = useState("");
  const [name, setName] = useState("");
  const [query, setQuery] = useState("SELECT *\nFROM ");
  const start = useMutation({
    mutationFn: () =>
      api<Dataset>("/api/v1/datasets/import", {
        method: "POST",
        body: JSON.stringify({ connection_id: connectionId, name: name.trim(), query }),
      }),
    onSuccess: (dataset) => {
      toast.success(`Importing ${dataset.name}`, { description: "It will appear as Ready when the query finishes." });
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
      void queryClient.invalidateQueries({ queryKey: ["palette"] });
      onDone();
    },
  });

  const lines = Math.max(query.split("\n").length, 6);
  const canSubmit = connectionId !== "" && name.trim() !== "" && query.trim() !== "" && !start.isPending;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (canSubmit) start.mutate();
  }

  return (
    <form onSubmit={submit} className="grid gap-4">
      <DialogHeader>
        <DialogTitle>Import from a database</DialogTitle>
        <DialogDescription>
          Run a read-only query on a saved connection and save its result as a dataset.
        </DialogDescription>
      </DialogHeader>

      {connections.data?.length === 0 ? (
        <div className="flex flex-col items-center gap-2 rounded-lg border border-dashed p-6 text-center">
          <DatabaseIcon className="size-6 text-muted-foreground" aria-hidden="true" />
          <p className="text-sm">No database connections in this workspace yet.</p>
          <Button asChild variant="link" size="sm">
            <Link to="/connections" onClick={onDone}>
              Set up a connection
            </Link>
          </Button>
        </div>
      ) : (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="grid gap-1.5">
              <Label htmlFor="import-connection">Connection</Label>
              <Select value={connectionId} onValueChange={setConnectionId} disabled={!connections.data}>
                <SelectTrigger id="import-connection" className="w-full">
                  <SelectValue placeholder={connections.isLoading ? "Loading…" : "Choose a connection"} />
                </SelectTrigger>
                <SelectContent position="popper">
                  {connections.data?.map((c) => {
                    const meta = kindMeta(c.kind);
                    return (
                      <SelectItem key={c.id} value={c.id}>
                        <meta.icon className="text-muted-foreground" />
                        {c.name}
                        <span className="text-xs text-muted-foreground">{meta.label}</span>
                      </SelectItem>
                    );
                  })}
                </SelectContent>
              </Select>
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="import-name">Dataset name</Label>
              <Input
                id="import-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Claims 2026"
                maxLength={200}
                required
              />
            </div>
          </div>

          <div className="grid gap-1.5">
            <Label htmlFor="import-query">SQL query</Label>
            <div className="overflow-hidden rounded-lg border bg-muted/40 focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/50">
              <div className="flex items-center justify-between border-b bg-muted/60 px-3 py-1.5 text-xs text-muted-foreground">
                <span className="font-mono">query.sql</span>
                <span>Read-only · {isMac ? "⌘" : "Ctrl"}+Enter to import</span>
              </div>
              <div className="flex max-h-72 overflow-auto font-mono text-[0.8rem] leading-6">
                <div
                  aria-hidden="true"
                  className="sticky left-0 shrink-0 bg-muted/60 px-2.5 py-2 text-right text-muted-foreground/70 select-none tabular-nums"
                >
                  {Array.from({ length: lines }, (_, i) => (
                    <div key={i}>{i + 1}</div>
                  ))}
                </div>
                <textarea
                  id="import-query"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
                      e.preventDefault();
                      if (canSubmit) start.mutate();
                    }
                  }}
                  rows={lines}
                  spellCheck={false}
                  autoCapitalize="off"
                  autoCorrect="off"
                  wrap="off"
                  className="min-w-0 flex-1 resize-none bg-transparent px-3 py-2 leading-6 outline-none"
                  required
                />
              </div>
            </div>
            <p className="text-xs text-muted-foreground">
              Bella runs the query in a read-only transaction where the database allows it.
            </p>
          </div>
        </>
      )}

      <ErrorNotice error={connections.error ?? start.error} />
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" disabled={!canSubmit}>
          {start.isPending && <Spinner />}
          Import
        </Button>
      </DialogFooter>
    </form>
  );
}
