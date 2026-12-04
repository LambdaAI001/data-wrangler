import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Trash2Icon, UserPlusIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";

import { api } from "../../api/client";
import type { Member, Role } from "../../api/types";
import { useMe } from "../../hooks";
import { ErrorNotice } from "../../components/ErrorNotice";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { initials } from "../shell/AppSidebar";
import { ConfirmDialog } from "../shell/ConfirmDialog";

export const ROLES: { value: Role; label: string }[] = [
  { value: "viewer", label: "Viewer" },
  { value: "member", label: "Member" },
  { value: "admin", label: "Admin" },
  { value: "owner", label: "Owner" },
];

function RoleSelect({ id, value, onChange, disabled, label }: { id?: string; value: Role; onChange: (role: Role) => void; disabled?: boolean; label?: string }) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as Role)} disabled={disabled}>
      <SelectTrigger id={id} className="w-32" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent position="popper" align="end">
        {ROLES.map((r) => (
          <SelectItem key={r.value} value={r.value}>
            {r.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export function Members({ workspaceId }: { workspaceId: string }) {
  const queryClient = useQueryClient();
  const me = useMe();
  const url = `/api/v1/workspaces/${workspaceId}/members`;
  const members = useQuery({ queryKey: ["members", workspaceId], queryFn: () => api<Member[]>(url) });
  const [email, setEmail] = useState("");
  const [newRole, setNewRole] = useState<Role>("member");
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ["members", workspaceId] });
  const owners = members.data?.filter((m) => m.role === "owner").length ?? 0;

  const add = useMutation({
    mutationFn: () => api<Member>(url, { method: "POST", body: JSON.stringify({ email: email.trim(), role: newRole }) }),
    onSuccess: (member) => {
      toast.success("Member added", { description: `${member.name ?? member.email ?? email} is now a ${member.role}.` });
      setEmail("");
      refresh();
    },
  });
  const change = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) =>
      api<Member>(`${url}/${userId}`, { method: "PATCH", body: JSON.stringify({ role }) }),
    onSuccess: (member) => {
      toast.success("Role updated", { description: `${member.name ?? member.email} is now a ${member.role}.` });
      refresh();
      void queryClient.invalidateQueries({ queryKey: ["me"] });
    },
  });

  async function remove(member: Member) {
    await api(`${url}/${member.user_id}`, { method: "DELETE" });
    toast.success("Member removed", { description: `${member.name ?? member.email} no longer has access.` });
    refresh();
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (email.trim()) add.mutate();
  }

  return (
    <div className="space-y-6">
      <form onSubmit={submit} className="rounded-xl border bg-card p-4">
        <h3 className="text-sm font-semibold">Add a member</h3>
        <p className="mb-3 text-xs text-muted-foreground">
          They must have signed in to Bella at least once.
        </p>
        <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="grid flex-1 gap-1.5">
            <Label htmlFor="invite-email" className="sr-only">
              Email
            </Label>
            <Input
              id="invite-email"
              type="email"
              placeholder="name@britam.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="off"
              required
            />
          </div>
          <RoleSelect value={newRole} onChange={setNewRole} label="Role for the new member" />
          <Button type="submit" disabled={add.isPending || !email.trim()}>
            {add.isPending ? <Spinner /> : <UserPlusIcon data-icon="inline-start" />}
            Add member
          </Button>
        </div>
        <ErrorNotice error={add.error} className="mb-0" />
      </form>

      <ErrorNotice error={members.error ?? change.error} />
      <div className="overflow-hidden rounded-xl border bg-card">
        <div className="flex items-center justify-between border-b px-4 py-2.5 text-xs font-medium text-muted-foreground">
          <span>{members.data ? `${members.data.length} member${members.data.length === 1 ? "" : "s"}` : "Members"}</span>
          <span>Role</span>
        </div>
        <ul className="divide-y">
          {members.isPending
            ? [0, 1, 2].map((i) => (
                <li key={i} className="flex items-center gap-3 px-4 py-3">
                  <Skeleton className="size-8 rounded-full" />
                  <div className="flex-1 space-y-1.5">
                    <Skeleton className="h-3.5 w-40" />
                    <Skeleton className="h-3 w-56 max-w-full" />
                  </div>
                </li>
              ))
            : members.data?.map((m) => {
                const isMe = m.user_id === me.data?.id;
                // A workspace must keep an owner: the API refuses, so don't offer it.
                const onlyOwner = m.role === "owner" && owners === 1;
                return (
                  <li key={m.user_id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                    <Avatar>
                      <AvatarFallback className="bg-brand/10 text-xs font-semibold text-brand">
                        {initials(m.name, m.email)}
                      </AvatarFallback>
                    </Avatar>
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-sm font-medium">
                        {m.name ?? m.email ?? "Unknown user"}
                        {isMe && <span className="ml-1.5 text-xs font-normal text-muted-foreground">(you)</span>}
                      </p>
                      <p className="truncate text-xs text-muted-foreground">
                        {m.email} · joined {new Date(m.joined_at).toLocaleDateString()}
                      </p>
                      {onlyOwner && (
                        <p className="text-xs text-muted-foreground">
                          The only owner. Make someone else an owner before changing this role.
                        </p>
                      )}
                    </div>
                    <div className="flex items-center gap-1">
                      <RoleSelect
                        value={m.role}
                        onChange={(role) => change.mutate({ userId: m.user_id, role })}
                        disabled={change.isPending || onlyOwner}
                        label={`Role of ${m.name ?? m.email ?? "member"}`}
                      />
                      <ConfirmDialog
                        trigger={
                          <Button
                            variant="ghost"
                            size="icon"
                            disabled={onlyOwner}
                            aria-label={`Remove ${m.name ?? m.email ?? "member"}`}
                          >
                            <Trash2Icon />
                          </Button>
                        }
                        title={isMe ? "Leave this workspace?" : `Remove ${m.name ?? m.email}?`}
                        description={
                          isMe
                            ? "You will lose access to its conversations and datasets."
                            : "They lose access to this workspace's conversations and datasets. Their past conversations stay."
                        }
                        confirmLabel={isMe ? "Leave" : "Remove member"}
                        onConfirm={() => remove(m)}
                      />
                    </div>
                  </li>
                );
              })}
        </ul>
      </div>
    </div>
  );
}
