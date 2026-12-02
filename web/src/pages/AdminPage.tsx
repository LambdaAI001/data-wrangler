import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../api/client";
import type { AdminUser, AdminWorkspace, Page } from "../api/types";
import { useSession } from "../auth";
import { ErrorNotice } from "../components/ErrorNotice";
import { ui } from "../ui";

/** Platform administration: every workspace and user (needs the bella-admin role). */
export function AdminPage() {
  const { isPlatformAdmin } = useSession();
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const query = search ? `&search=${encodeURIComponent(search)}` : "";
  const workspaces = useQuery({
    queryKey: ["admin", "workspaces", search],
    queryFn: () => api<Page<AdminWorkspace>>(`/api/v1/admin/workspaces?limit=100${query}`),
    enabled: isPlatformAdmin,
  });
  const users = useQuery({
    queryKey: ["admin", "users", search],
    queryFn: () => api<Page<AdminUser>>(`/api/v1/admin/users?limit=100${query}`),
    enabled: isPlatformAdmin,
  });
  const setBudget = useMutation({
    mutationFn: ({ id, budget }: { id: string; budget: number | null }) =>
      api(`/api/v1/admin/workspaces/${id}/budget`, {
        method: "PUT",
        body: JSON.stringify({ monthly_token_budget: budget }),
      }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["admin", "workspaces"] }),
  });

  function editBudget(workspace: AdminWorkspace) {
    const answer = window.prompt(
      `Monthly token budget for ${workspace.name} (empty for none)`,
      workspace.monthly_token_budget?.toString() ?? "",
    );
    if (answer === null) return;
    const budget = answer.trim() === "" ? null : Number(answer);
    if (budget !== null && (!Number.isInteger(budget) || budget < 0)) return;
    setBudget.mutate({ id: workspace.id, budget });
  }

  if (!isPlatformAdmin) return <p>This page needs the platform administrator role.</p>;

  return (
    <div className={ui.page}>
      <h2 className={ui.h2}>Platform admin</h2>
      <input className={ui.input} placeholder="Search workspaces and users" value={search} onChange={(e) => setSearch(e.target.value)} />
      <h3 className={ui.h3}>Workspaces ({workspaces.data?.total ?? "…"})</h3>
      <ErrorNotice error={workspaces.error ?? setBudget.error} />
      <table className={ui.table}>
        <thead>
          <tr>
            <th>Name</th>
            <th>Members</th>
            <th>Datasets</th>
            <th>Tokens this month</th>
            <th>Budget</th>
          </tr>
        </thead>
        <tbody>
          {workspaces.data?.items.map((w) => (
            <tr key={w.id}>
              <td>{w.name}</td>
              <td>{w.members}</td>
              <td>{w.datasets}</td>
              <td>{w.tokens_this_month.toLocaleString()}</td>
              <td>
                {w.monthly_token_budget?.toLocaleString() ?? "none"}{" "}
                <button className={ui.link} onClick={() => editBudget(w)}>
                  Edit
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3 className={ui.h3}>Users ({users.data?.total ?? "…"})</h3>
      <ErrorNotice error={users.error} />
      <table className={ui.table}>
        <thead>
          <tr>
            <th>Name</th>
            <th>Email</th>
            <th>Workspaces</th>
            <th>Joined</th>
          </tr>
        </thead>
        <tbody>
          {users.data?.items.map((u) => (
            <tr key={u.id}>
              <td>{u.name}</td>
              <td>{u.email}</td>
              <td>{u.workspaces}</td>
              <td>{new Date(u.created_at).toLocaleDateString()}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
