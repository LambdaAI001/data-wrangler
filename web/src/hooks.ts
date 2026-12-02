import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { useLocation, useNavigate } from "react-router";

import { api } from "./api/client";
import type { Me, Role, Workspace } from "./api/types";
import { useSession } from "./auth";

export function useMe() {
  const { user } = useSession();
  return useQuery({ queryKey: ["me"], queryFn: () => api<Me>("/api/v1/me"), enabled: !!user });
}

/** The selected workspace (falling back to the first) and the caller's role in it. */
export function useWorkspace(): { workspace: Workspace | null; role: Role | null } {
  const { workspaceId } = useSession();
  const { data } = useMe();
  const workspace =
    data?.workspaces.find((w) => w.id === workspaceId) ?? data?.workspaces[0] ?? null;
  return { workspace, role: workspace?.role ?? null };
}

const RANK: Record<Role, number> = { viewer: 0, member: 1, admin: 2, owner: 3 };

export function atLeast(role: Role | null, minimum: Role): boolean {
  return role !== null && RANK[role] >= RANK[minimum];
}

/**
 * The section root for a path whose page belongs to one workspace (a conversation or a
 * dataset), so switching workspace does not leave it on another workspace's record.
 */
export function sectionRoot(pathname: string): string | null {
  const match = /^\/(chat|datasets)\/[^/]+/.exec(pathname);
  return match ? `/${match[1]}` : null;
}

/** Switch workspace: store the choice, refetch everything but /me, leave per-record pages. */
export function useSwitchWorkspace(): (id: string) => void {
  const { workspaceId, selectWorkspace } = useSession();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  return useCallback(
    (id: string) => {
      if (id === workspaceId) return;
      selectWorkspace(id);
      void queryClient.invalidateQueries({ predicate: (q) => q.queryKey[0] !== "me" });
      const root = sectionRoot(pathname);
      if (root) void navigate(root);
    },
    [workspaceId, selectWorkspace, queryClient, navigate, pathname],
  );
}
