import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useRef, useState } from "react";
import { Link } from "react-router";

import { api } from "../api/client";
import type { Connection, Dataset, Page } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { statusClass, ui } from "../ui";
import { atLeast, useWorkspace } from "../hooks";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

export function DatasetsPage() {
  const { workspace, role } = useWorkspace();
  const canWrite = atLeast(role, "member");
  const datasets = useQuery({
    queryKey: ["datasets", workspace?.id],
    queryFn: () => api<Page<Dataset>>("/api/v1/datasets?limit=200"),
    // Uploads finish in the background: poll while anything is still processing.
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.status === "processing") ? 2000 : false,
  });

  return (
    <div className={ui.page}>
      <h2 className={ui.h2}>Datasets</h2>
      {canWrite && (
        <div className="flex flex-wrap items-stretch gap-3">
          <Upload />
          <ImportFromConnection />
        </div>
      )}
      <ErrorNotice error={datasets.error} />
      <table className={ui.table}>
        <thead>
          <tr>
            <th>Name</th>
            <th>Status</th>
            <th>Rows</th>
            <th>Columns</th>
            <th>Source</th>
            <th>Size</th>
          </tr>
        </thead>
        <tbody>
          {datasets.data?.items.map((d) => (
            <tr key={d.id}>
              <td>
                <Link className={ui.anchor} to={`/datasets/${d.id}`}>{d.name}</Link>
              </td>
              <td>
                <span className={statusClass(d.status)}>{d.status}</span>
                {d.error_message && <div className={`${ui.muted} text-sm`}>{d.error_message}</div>}
              </td>
              <td>{d.row_count?.toLocaleString() ?? "–"}</td>
              <td>{d.column_count ?? "–"}</td>
              <td>{d.connection_id ? "database" : d.original_filename}</td>
              <td>{d.connection_id ? "–" : formatBytes(d.size_bytes)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {datasets.data?.items.length === 0 && <p className={ui.muted}>No datasets yet.</p>}
    </div>
  );
}

function Upload() {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const upload = useMutation({
    mutationFn: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return api("/api/v1/datasets", { method: "POST", body: form });
    },
    onSuccess: () => {
      if (input.current) input.current.value = "";
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
  return (
    <div className={ui.panel}>
      <strong>Upload a file</strong>
      <p className={`${ui.muted} text-sm`}>CSV, Excel (.xlsx), JSON or Parquet, up to 1 GB.</p>
      <input className={ui.input}
        ref={input}
        type="file"
        accept=".csv,.xlsx,.json,.parquet"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) upload.mutate(file);
        }}
        disabled={upload.isPending}
      />
      {upload.isPending && <p className={ui.muted}>Uploading…</p>}
      <ErrorNotice error={upload.error} />
    </div>
  );
}

function ImportFromConnection() {
  const { workspace } = useWorkspace();
  const queryClient = useQueryClient();
  const connections = useQuery({
    queryKey: ["connections", workspace?.id],
    queryFn: () => api<Connection[]>("/api/v1/connections"),
  });
  const [connectionId, setConnectionId] = useState("");
  const [name, setName] = useState("");
  const [query, setQuery] = useState("SELECT * FROM ");
  const start = useMutation({
    mutationFn: () =>
      api("/api/v1/datasets/import", {
        method: "POST",
        body: JSON.stringify({ connection_id: connectionId, name, query }),
      }),
    onSuccess: () => {
      setName("");
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
    },
  });
  if (!connections.data?.length) return null;

  function submit(e: FormEvent) {
    e.preventDefault();
    start.mutate();
  }
  return (
    <form className={`${ui.panel} flex-1`} onSubmit={submit}>
      <strong>Import from a database</strong>
      <div className={ui.row}>
        <select className={ui.input} value={connectionId} onChange={(e) => setConnectionId(e.target.value)} required>
          <option value="">Connection…</option>
          {connections.data.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name} ({c.kind})
            </option>
          ))}
        </select>
        <input className={ui.input} placeholder="Dataset name" value={name} onChange={(e) => setName(e.target.value)} required />
      </div>
      <textarea
        className={`${ui.input} w-full font-mono text-sm`}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        rows={3}
        aria-label="SQL query"
      />
      <button className={ui.button} type="submit" disabled={start.isPending}>
        Import
      </button>
      <ErrorNotice error={start.error} />
    </form>
  );
}
