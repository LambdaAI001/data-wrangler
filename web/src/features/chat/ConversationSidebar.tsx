import { useQuery } from "@tanstack/react-query";
import { MoreHorizontalIcon, PencilIcon, PinIcon, PinOffIcon, Trash2Icon } from "lucide-react";
import { useMemo, useState } from "react";
import { NavLink, useMatch } from "react-router";

import { api } from "@/api/client";
import type { ConversationSummary, Page } from "@/api/types";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  SidebarGroup,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSkeleton,
} from "@/components/ui/sidebar";
import { useWorkspace } from "@/hooks";

import { useUpdateConversation } from "./conversation-actions";
import { conversationTitle, groupConversations } from "./conversation-groups";
import { DeleteConversationDialog } from "./DeleteConversationDialog";
import { RenameConversationDialog } from "./RenameConversationDialog";

export function useConversations() {
  const { workspace } = useWorkspace();
  return useQuery({
    queryKey: ["conversations", workspace?.id],
    queryFn: () => api<Page<ConversationSummary>>("/api/v1/conversations?limit=200"),
  });
}

interface RecentConversationsProps {
  /** Called after choosing a conversation (closes the mobile sidebar). */
  onNavigate?: () => void;
}

/**
 * The conversation history inside the app sidebar, grouped Today / Yesterday / …
 * Hidden when the sidebar is collapsed to icons; Search (Ctrl K) finds older chats.
 */
export function RecentConversations({ onNavigate }: RecentConversationsProps) {
  const conversations = useConversations();
  const activeId = useMatch("/chat/:conversationId")?.params.conversationId;
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);
  const [renaming, setRenaming] = useState<ConversationSummary | null>(null);
  const update = useUpdateConversation();
  const count = conversations.data?.items.length ?? 0;
  const groups = useMemo(
    () => groupConversations(conversations.data?.items ?? [], new Date()),
    [conversations.data],
  );

  return (
    <nav aria-label="Conversations" className="group-data-[collapsible=icon]:hidden">
      {conversations.isPending && (
        <SidebarGroup>
          <SidebarGroupLabel>Recent</SidebarGroupLabel>
          <SidebarMenu role="status" aria-label="Loading conversations">
            {[0, 1, 2, 3, 4].map((i) => (
              <SidebarMenuItem key={i}>
                <SidebarMenuSkeleton />
              </SidebarMenuItem>
            ))}
          </SidebarMenu>
        </SidebarGroup>
      )}
      {conversations.isError && (
        <SidebarGroup>
          <p role="alert" className="px-2 text-xs text-destructive">
            Could not load conversations.{" "}
            <button
              type="button"
              className="underline underline-offset-2"
              onClick={() => void conversations.refetch()}
            >
              Retry
            </button>
          </p>
        </SidebarGroup>
      )}
      {conversations.isSuccess && count === 0 && (
        <SidebarGroup>
          <SidebarGroupLabel>Recent</SidebarGroupLabel>
          <p className="px-2 text-xs text-muted-foreground">Your conversations will appear here.</p>
        </SidebarGroup>
      )}
      {groups.map((group) => (
        <SidebarGroup key={group.label} className="py-1.5" aria-label={group.label}>
          <SidebarGroupLabel className="px-3 text-xs font-medium text-muted-foreground">
            {group.label}
          </SidebarGroupLabel>
          <SidebarMenu>
            {group.items.map((c) => {
              const title = conversationTitle(c);
              const active = c.id === activeId;
              return (
                <SidebarMenuItem key={c.id}>
                  <SidebarMenuButton
                    asChild
                    isActive={active}
                    className="h-9 rounded-full px-3 text-sm font-normal text-sidebar-foreground/90 data-active:font-medium md:group-has-data-[sidebar=menu-action]/menu-item:pr-3 md:group-hover/menu-item:pr-9! md:group-focus-within/menu-item:pr-9! md:data-active:pr-9!"
                  >
                    <NavLink
                      to={`/chat/${c.id}`}
                      onClick={onNavigate}
                      aria-current={active ? "page" : undefined}
                      title={title}
                    >
                      <span>{title}</span>
                    </NavLink>
                  </SidebarMenuButton>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <SidebarMenuAction
                        showOnHover
                        className="top-1/2! right-2 -translate-y-1/2 rounded-full"
                        aria-label={`Options for ${title}`}
                      >
                        <MoreHorizontalIcon />
                      </SidebarMenuAction>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent side="right" align="start">
                      <DropdownMenuItem onSelect={() => setRenaming(c)}>
                        <PencilIcon /> Rename
                      </DropdownMenuItem>
                      <DropdownMenuItem onSelect={() => update.mutate({ id: c.id, pinned: !c.pinned_at })}>
                        {c.pinned_at ? <PinOffIcon /> : <PinIcon />} {c.pinned_at ? "Unpin" : "Pin"}
                      </DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(c)}>
                        <Trash2Icon /> Delete
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </SidebarMenuItem>
              );
            })}
          </SidebarMenu>
        </SidebarGroup>
      ))}
      <RenameConversationDialog conversation={renaming} onClose={() => setRenaming(null)} />
      <DeleteConversationDialog
        conversation={deleting}
        isActive={deleting !== null && deleting.id === activeId}
        onClose={() => setDeleting(null)}
      />
    </nav>
  );
}
