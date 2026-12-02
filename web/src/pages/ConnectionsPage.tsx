import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { api } from "../api/client";
import type { Connection, ConnectionKind } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { ui } from "../ui";
import { atLeast, useWorkspace } from "../hooks";

const EMPTY = { name: "", kind: "postgres" as ConnectionKind, host: "", port: "", database: "", username: "", password: "" };

export function ConnectionsPage() {
  const { workspace, role } = useWorkspace();
  const canManage = atLeast(role, "admin");
  const queryClient = useQueryClient();
  const connections = useQuery({
    queryKey: ["connections", workspace?.id],
    queryFn: () => api<Connection[]>("/api/v1/connections"),
  });
  const [form, setForm] = useState(EMPTY);
  const [testResult, setTestResult] = useState<Record<string, string>>({});

  const create = useMutation({
    mutationFn: () =>
      api("/api/v1/connections", {
        method: "POST",
        body: JSON.stringify({ ...form, port: form.port ? Number(form.port) : null }),
      }),
    onSuccess: () => {
      setForm(EMPTY);
      void queryClient.invalidateQueries({ queryKey: ["connections"] });
    },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api(`/api/v1/connections/${id}`, { method: "DELETE" }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["connections"] }),
  });

  async function test(id: string) {
    setTestResult((r) => ({ ...r, [id]: "Testing…" }));
    try {
      await api(`/api/v1/connections/${id}/test`, { method: "POST" });
      setTestResult((r) => ({ ...r, [id]: "Connected." }));
    } catch (error) {
      setTestResult((r) => ({ ...r, [id]: error instanceof Error ? error.message : "Failed." }));
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    create.mutate();
  }
  const set = (key: keyof typeof EMPTY) => (value: string) => setForm({ ...form, [key]: value });

  return (
    <div className={ui.page}>
      <h2 className={ui.h2}>Database connections</h2>
      <p className={ui.muted}>
        Import query results from your databases as datasets. Use an account with read-only
        rights; Bella also runs imports in read-only transactions where the database allows.
      </p>
      <ErrorNotice error={connections.error ?? remove.error} />
      <table className={ui.table}>
        <thead>
          <tr>
            <th>Name</th>
            <th>Database</th>
            <th>Host</th>
            <th>User</th>
            {canManage && <th />}
          </tr>
        </thead>
        <tbody>
          {connections.data?.map((c) => (
            <tr key={c.id}>
              <td>{c.name}</td>
              <td>
                {c.kind}: {c.database}
              </td>
              <td>
                {c.host}:{c.port}
              </td>
              <td>{c.username}</td>
              {canManage && (
                <td className="whitespace-nowrap">
                  <button className={ui.link} onClick={() => void test(c.id)}>
                    Test
                  </button>
                  <button
                    className={ui.danger}
                    onClick={() => window.confirm(`Delete ${c.name}?`) && remove.mutate(c.id)}
                  >
                    Delete
                  </button>
                  {testResult[c.id] && <div className="text-sm">{testResult[c.id]}</div>}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {connections.data?.length === 0 && <p className={ui.muted}>No connections yet.</p>}

      {canManage && (
        <form className={ui.panel} onSubmit={submit}>
          <strong>Add a connection</strong>
          <div className="my-2 grid grid-cols-[repeat(auto-fill,minmax(200px,1fr))] gap-2">
            <input className={ui.input} placeholder="Name" value={form.name} onChange={(e) => set("name")(e.target.value)} required />
            <select className={ui.input} value={form.kind} onChange={(e) => set("kind")(e.target.value)}>
              <option value="postgres">PostgreSQL</option>
              <option value="mysql">MySQL</option>
              <option value="sqlserver">SQL Server</option>
            </select>
            <input className={ui.input} placeholder="Host" value={form.host} onChange={(e) => set("host")(e.target.value)} required />
            <input className={ui.input} placeholder="Port (default)" value={form.port} onChange={(e) => set("port")(e.target.value)} />
            <input className={ui.input} placeholder="Database" value={form.database} onChange={(e) => set("database")(e.target.value)} required />
            <input className={ui.input} placeholder="Username" value={form.username} onChange={(e) => set("username")(e.target.value)} required />
            <input className={ui.input}
              type="password"
              placeholder="Password"
              autoComplete="new-password"
              value={form.password}
              onChange={(e) => set("password")(e.target.value)}
              required
            />
          </div>
          <button className={ui.button} type="submit" disabled={create.isPending}>
            Save connection
          </button>
          <ErrorNotice error={create.error} />
        </form>
      )}
    </div>
  );
}
