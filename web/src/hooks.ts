import { useQuery } from "@tanstack/react-query";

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
