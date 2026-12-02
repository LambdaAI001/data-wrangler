import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { NavLink, Outlet } from "react-router";

import { useSession } from "../auth";
import { atLeast, useMe, useWorkspace } from "../hooks";
import { ui } from "../ui";
import { ErrorNotice } from "./ErrorNotice";

const navClass = ({ isActive }: { isActive: boolean }) =>
  `rounded-lg px-2.5 py-1 ${isActive ? "bg-sky-50 text-sky-800 dark:bg-sky-950 dark:text-sky-300" : "hover:bg-stone-100 dark:hover:bg-stone-800"}`;

export function Layout() {
  const { user, loading, signIn, signOut, isPlatformAdmin, selectWorkspace } = useSession();
  const me = useMe();
  const { workspace, role } = useWorkspace();
  const queryClient = useQueryClient();

  // Keep the stored selection valid (first visit, or removed from a workspace).
  useEffect(() => {
    if (workspace) selectWorkspace(workspace.id);
  }, [workspace, selectWorkspace]);

  if (loading) return <div className="mx-auto my-[15vh] max-w-md space-y-3 text-center">Loading…</div>;
  if (!user) {
    return (
      <div className="mx-auto my-[15vh] max-w-md space-y-3 text-center">
        <h1 className={ui.h1}>Bella</h1>
        <p>Ask questions about your data. Every number comes from code that ran on it.</p>
        <button className={ui.button} onClick={() => void signIn()}>Sign in</button>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col bg-stone-50 text-stone-900 dark:bg-stone-950 dark:text-stone-100">
      <header className="flex items-center gap-4 border-b border-stone-200 bg-white px-5 py-2 dark:border-stone-800 dark:bg-stone-900">
        <span className="text-lg font-bold">Bella</span>
        {me.data && me.data.workspaces.length > 0 && (
          <select className={ui.input}
            aria-label="Workspace"
            value={workspace?.id ?? ""}
            onChange={(e) => {
              selectWorkspace(e.target.value);
              void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "me" });
            }}
          >
            {me.data.workspaces.map((w) => (
              <option key={w.id} value={w.id}>
                {w.name} ({w.role})
              </option>
            ))}
          </select>
        )}
        <nav className="flex gap-1">
          <NavLink className={navClass} to="/chat">Chat</NavLink>
          <NavLink className={navClass} to="/datasets">Datasets</NavLink>
          <NavLink className={navClass} to="/connections">Connections</NavLink>
          {atLeast(role, "admin") && <NavLink className={navClass} to="/settings">Workspace</NavLink>}
          {isPlatformAdmin && <NavLink className={navClass} to="/admin">Platform admin</NavLink>}
        </nav>
        <span className="flex-1" />
        <span className={ui.muted}>{me.data?.email ?? user.profile.email}</span>
        <button className={ui.link} onClick={() => void signOut()}>
          Sign out
        </button>
      </header>
      <main className="flex min-h-0 flex-1 flex-col">
        {me.error ? <ErrorNotice error={me.error} /> : workspace ? <Outlet /> : <p>Loading…</p>}
      </main>
    </div>
  );
}
