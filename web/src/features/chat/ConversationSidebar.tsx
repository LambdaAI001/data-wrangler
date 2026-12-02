import { useQuery } from "@tanstack/react-query";
import { MessageSquareIcon, MoreHorizontalIcon, SearchIcon, SquarePenIcon, Trash2Icon } from "lucide-react";
import { useMemo, useState } from "react";
import { NavLink, useNavigate } from "react-router";

import { api } from "@/api/client";
import type { ConversationSummary, Page } from "@/api/types";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { useWorkspace } from "@/hooks";
import { cn } from "@/lib/utils";

import { conversationTitle, groupConversations } from "./conversation-groups";
import { DeleteConversationDialog } from "./DeleteConversationDialog";
import { RobotIllustration } from "./Mascot";

export function useConversations() {
  const { workspace } = useWorkspace();
  return useQuery({
    queryKey: ["conversations", workspace?.id],
    queryFn: () => api<Page<ConversationSummary>>("/api/v1/conversations?limit=200"),
  });
}

function SidebarSkeleton() {
  return (
    <div className="space-y-2 px-2 py-2" role="status" aria-label="Loading conversations">
      <Skeleton className="h-3 w-16" />
      {["w-3/4", "w-11/12", "w-2/3", "w-5/6", "w-4/5"].map((width) => (
        <Skeleton key={width} className={cn("h-7", width)} />
      ))}
    </div>
  );
}

interface RowProps {
  conversation: ConversationSummary;
  active: boolean;
  onNavigate?: () => void;
  onDelete: () => void;
}

function ConversationRow({ conversation, active, onNavigate, onDelete }: RowProps) {
  const title = conversationTitle(conversation);
  return (
    <li className="group/row relative">
      <NavLink
        to={`/chat/${conversation.id}`}
        onClick={onNavigate}
        aria-current={active ? "page" : undefined}
        className={cn(
          "flex h-8 items-center rounded-lg pr-8 pl-2.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring",
          active
            ? "bg-brand/10 font-medium text-brand dark:bg-brand/15"
            : "text-foreground/80 hover:bg-muted hover:text-foreground",
        )}
        title={title}
      >
        <span className="truncate">{title}</span>
      </NavLink>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            type="button"
            variant="ghost"
            size="icon-xs"
            aria-label={`Options for ${title}`}
            className="absolute top-1/2 right-1 -translate-y-1/2 opacity-0 group-hover/row:opacity-100 focus-visible:opacity-100 aria-expanded:opacity-100 max-md:opacity-100"
          >
            <MoreHorizontalIcon />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuItem variant="destructive" onSelect={onDelete}>
            <Trash2Icon /> Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  );
}

export interface ConversationSidebarProps {
  activeId?: string;
  /** Called after navigating (closes the mobile sheet). */
  onNavigate?: () => void;
  className?: string;
}

/** The chat page's conversation list: search, Today / Yesterday / … groups, new chat. */
export function ConversationSidebar({ activeId, onNavigate, className }: ConversationSidebarProps) {
  const conversations = useConversations();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [deleting, setDeleting] = useState<ConversationSummary | null>(null);
  const groups = useMemo(
    () => groupConversations(conversations.data?.items ?? [], new Date(), query),
    [conversations.data, query],
  );
  const total = conversations.data?.items.length ?? 0;

  return (
    <nav aria-label="Conversations" className={cn("flex h-full min-h-0 flex-col gap-2 py-3", className)}>
      <div className="space-y-2 px-3">
        <Button
          type="button"
          variant="outline"
          className="w-full justify-start gap-2 bg-background"
          onClick={() => {
            void navigate("/chat");
            onNavigate?.();
          }}
        >
          <SquarePenIcon aria-hidden="true" /> New chat
        </Button>
        <div className="relative">
          <SearchIcon
            className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            type="search"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search conversations"
            aria-label="Search conversations"
            className="h-8 pl-8 text-sm"
          />
        </div>
      </div>
      <ScrollArea className="min-h-0 flex-1">
        <div className="px-2 pb-2">
          {conversations.isPending && <SidebarSkeleton />}
          {conversations.isError && (
            <p role="alert" className="px-2 py-2 text-sm text-destructive">
              Could not load conversations.{" "}
              <button
                type="button"
                className="underline underline-offset-2"
                onClick={() => void conversations.refetch()}
              >
                Retry
              </button>
            </p>
          )}
          {conversations.isSuccess && total === 0 && (
            <div className="flex flex-col items-center gap-2 px-4 py-8 text-center text-sm text-muted-foreground">
              <RobotIllustration size={72} className="h-auto w-16 opacity-90" />
              No conversations yet.
            </div>
          )}
          {conversations.isSuccess && total > 0 && groups.length === 0 && (
            <p className="flex items-center gap-2 px-2 py-4 text-sm text-muted-foreground">
              <MessageSquareIcon className="size-4" aria-hidden="true" /> No matches.
            </p>
          )}
          {groups.map((group) => (
            <section key={group.label} className="mt-3 first:mt-1" aria-label={group.label}>
              <h3 className="px-2.5 pb-1 text-xs font-medium text-muted-foreground">{group.label}</h3>
              <ul className="m-0 list-none space-y-0.5 p-0">
                {group.items.map((c) => (
                  <ConversationRow
                    key={c.id}
                    conversation={c}
                    active={c.id === activeId}
                    onNavigate={onNavigate}
                    onDelete={() => setDeleting(c)}
                  />
                ))}
              </ul>
            </section>
          ))}
        </div>
      </ScrollArea>
      <DeleteConversationDialog
        conversation={deleting}
        isActive={deleting?.id === activeId}
        onClose={() => setDeleting(null)}
      />
    </nav>
  );
}
