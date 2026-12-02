import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, useState } from "react";

import { api } from "../api/client";
import type { AuditEvent, Member, Role, UsageReport } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { ui } from "../ui";
import { atLeast, useWorkspace } from "../hooks";

type Tab = "members" | "usage" | "audit";

/** Workspace administration (admins and owners). */
export function SettingsPage() {
  const { workspace, role } = useWorkspace();
  const [tab, setTab] = useState<Tab>("members");
  if (!workspace) return null;
  if (!atLeast(role, "admin")) return <p>Only workspace admins and owners can see this page.</p>;
  return (
    <div className={ui.page}>
      <h2 className={ui.h2}>{workspace.name}</h2>
      <div className="mb-3 flex gap-1 border-b border-stone-200 dark:border-stone-800" role="tablist">
        {(["members", "usage", "audit"] as Tab[]).map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={`-mb-px cursor-pointer border-b-2 px-3.5 py-1.5 ${tab === t ? "border-sky-800 dark:border-sky-400" : `border-transparent ${ui.muted}`}`} onClick={() => setTab(t)}>
            {{ members: "Members", usage: "Usage & budget", audit: "Audit log" }[t]}
          </button>
        ))}
      </div>
      {tab === "members" && <Members workspaceId={workspace.id} />}
      {tab === "usage" && <Usage workspaceId={workspace.id} isOwner={role === "owner"} />}
      {tab === "audit" && <Audit workspaceId={workspace.id} />}
    </div>
  );
}

const ROLES: Role[] = ["viewer", "member", "admin", "owner"];

function Members({ workspaceId }: { workspaceId: string }) {
  const queryClient = useQueryClient();
  const url = `/api/v1/workspaces/${workspaceId}/members`;
  const members = useQuery({ queryKey: ["members", workspaceId], queryFn: () => api<Member[]>(url) });
  const [email, setEmail] = useState("");
  const [newRole, setNewRole] = useState<Role>("member");
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ["members", workspaceId] });
  const add = useMutation({
    mutationFn: () => api(url, { method: "POST", body: JSON.stringify({ email, role: newRole }) }),
    onSuccess: () => {
      setEmail("");
      refresh();
    },
  });
  const change = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) =>
      api(`${url}/${userId}`, { method: "PATCH", body: JSON.stringify({ role }) }),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (userId: string) => api(`${url}/${userId}`, { method: "DELETE" }),
    onSuccess: refresh,
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    add.mutate();
  }
  return (
    <>
      <ErrorNotice error={members.error ?? change.error ?? remove.error} />
      <table className={ui.table}>
        <thead>
          <tr>
            <th>Member</th>
            <th>Role</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {members.data?.map((m) => (
            <tr key={m.user_id}>
              <td>
                {m.name} <span className={ui.muted}>{m.email}</span>
              </td>
              <td>
                <select className={ui.input}
                  aria-label={`Role of ${m.email ?? m.name}`}
                  value={m.role}
                  onChange={(e) => change.mutate({ userId: m.user_id, role: e.target.value as Role })}
                >
                  {ROLES.map((r) => (
                    <option key={r}>{r}</option>
                  ))}
                </select>
              </td>
              <td>
                <button className={ui.danger} onClick={() => window.confirm(`Remove ${m.email}?`) && remove.mutate(m.user_id)}>
                  Remove
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <form className={ui.panelRow} onSubmit={submit}>
        <input className={ui.input} type="email" placeholder="Email of someone who has signed in to Bella" value={email} onChange={(e) => setEmail(e.target.value)} required />
        <select className={ui.input} value={newRole} onChange={(e) => setNewRole(e.target.value as Role)}>
          {ROLES.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
        <button className={ui.button} type="submit">Add member</button>
      </form>
      <ErrorNotice error={add.error} />
    </>
  );
}

function Usage({ workspaceId, isOwner }: { workspaceId: string; isOwner: boolean }) {
  const queryClient = useQueryClient();
  const [groupBy, setGroupBy] = useState("day");
  const usage = useQuery({
    queryKey: ["usage", workspaceId, groupBy],
    queryFn: () => api<UsageReport>(`/api/v1/workspaces/${workspaceId}/usage?group_by=${groupBy}`),
  });
  const [budget, setBudget] = useState("");
  const save = useMutation({
    mutationFn: () =>
      api(`/api/v1/workspaces/${workspaceId}`, {
        method: "PATCH",
        body: JSON.stringify({ monthly_token_budget: budget === "" ? null : Number(budget) }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["usage", workspaceId] });
      void queryClient.invalidateQueries({ queryKey: ["me"] });
    },
  });
  const report = usage.data;
  return (
    <>
      <ErrorNotice error={usage.error} />
      {report && (
        <p>
          This month: <strong>{report.used_this_month.toLocaleString()}</strong> tokens
          {report.monthly_token_budget !== null &&
            ` of ${report.monthly_token_budget.toLocaleString()} (${Math.round((100 * report.used_this_month) / Math.max(report.monthly_token_budget, 1))}%)`}
          .
        </p>
      )}
      {isOwner && (
        <div className={ui.panelRow}>
          <input className={ui.input}
            type="number"
            min={0}
            placeholder={report?.monthly_token_budget?.toString() ?? "No monthly budget"}
            value={budget}
            onChange={(e) => setBudget(e.target.value)}
            aria-label="Monthly token budget"
          />
          <button className={ui.button} onClick={() => save.mutate()}>{budget === "" ? "Remove budget" : "Set budget"}</button>
          <ErrorNotice error={save.error} />
        </div>
      )}
      <label>
        Group by{" "}
        <select className={ui.input} value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
          <option value="day">day</option>
          <option value="user">user</option>
          <option value="model">model</option>
        </select>
      </label>
      <table className={ui.table}>
        <thead>
          <tr>
            <th>{groupBy}</th>
            <th>Answers</th>
            <th>Tokens in</th>
            <th>Tokens out</th>
            <th>Est. cost</th>
          </tr>
        </thead>
        <tbody>
          {report?.groups.map((g) => (
            <tr key={g.key ?? "none"}>
              <td>{g.key ?? "–"}</td>
              <td>{g.answers}</td>
              <td>{g.prompt_tokens.toLocaleString()}</td>
              <td>{g.completion_tokens.toLocaleString()}</td>
              <td>{g.cost_usd !== null ? `$${Number(g.cost_usd).toFixed(4)}` : "unpriced"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function Audit({ workspaceId }: { workspaceId: string }) {
  const events = useQuery({
    queryKey: ["audit", workspaceId],
    queryFn: () => api<AuditEvent[]>(`/api/v1/workspaces/${workspaceId}/audit-events?limit=200`),
  });
  return (
    <>
      <ErrorNotice error={events.error} />
      <table className={ui.table}>
        <thead>
          <tr>
            <th>When</th>
            <th>Action</th>
            <th>Resource</th>
            <th>Details</th>
          </tr>
        </thead>
        <tbody>
          {events.data?.map((e) => (
            <tr key={e.id}>
              <td>{new Date(e.created_at).toLocaleString()}</td>
              <td>{e.action}</td>
              <td className="text-sm">
                {e.resource_type} {e.resource_id?.slice(0, 8)}
              </td>
              <td className="text-sm">
                <code>{JSON.stringify(e.details)}</code>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
