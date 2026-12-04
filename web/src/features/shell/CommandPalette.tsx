import { useQuery } from "@tanstack/react-query";
import {
  BuildingIcon,
  MessageSquareIcon,
  MoonIcon,
  SquarePenIcon,
  SunIcon,
  TableIcon,
  UploadIcon,
} from "lucide-react";
import { useEffect } from "react";
import { useNavigate } from "react-router";

import { api } from "../../api/client";
import type { ConversationSummary, Dataset, Page, Workspace } from "../../api/types";
import { useSwitchWorkspace } from "../../hooks";
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { Spinner } from "@/components/ui/spinner";
import { useTheme } from "@/lib/theme";
import { THEMES } from "./AppSidebar";
import type { NavItem } from "./nav";
import { RoleBadge } from "./RoleBadge";
import { conversationTitle } from "../chat/conversation-groups";

/** True for the palette's keyboard shortcut: Ctrl+K, or Cmd+K on a Mac. */
export function isPaletteShortcut(event: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">): boolean {
  return event.key.toLowerCase() === "k" && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey;
}

/** Opens `setOpen` on Ctrl/Cmd+K anywhere in the app (toggles when already open). */
export function usePaletteShortcut(setOpen: (update: (open: boolean) => boolean) => void): void {
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isPaletteShortcut(event)) return;
      event.preventDefault();
      setOpen((open) => !open);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [setOpen]);
}

interface CommandPaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  items: NavItem[];
  workspaces: Workspace[];
  currentWorkspace: Workspace | null;
}

export function CommandPalette({ open, onOpenChange, items, workspaces, currentWorkspace }: CommandPaletteProps) {
  const navigate = useNavigate();
  const switchWorkspace = useSwitchWorkspace();
  const { theme, resolvedTheme, setTheme } = useTheme();
  const workspaceId = currentWorkspace?.id;

  // Fetched only while the palette is open, under their own keys (other pages page these lists).
  const conversations = useQuery({
    queryKey: ["palette", "conversations", workspaceId],
    queryFn: () => api<Page<ConversationSummary>>("/api/v1/conversations?limit=100"),
    enabled: open && !!workspaceId,
    staleTime: 30_000,
  });
  const datasets = useQuery({
    queryKey: ["palette", "datasets", workspaceId],
    queryFn: () => api<Page<Dataset>>("/api/v1/datasets?limit=200"),
    enabled: open && !!workspaceId,
    staleTime: 30_000,
  });

  function run(action: () => void) {
    onOpenChange(false);
    action();
  }

  const loading = conversations.isLoading || datasets.isLoading;

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Command palette"
      description="Search pages, conversations and datasets, or run a command"
      className="sm:max-w-xl"
    >
      {/* shadcn's CommandDialog no longer renders cmdk's root: without <Command> the input
          and items have no store and the whole app crashes on open. */}
      <Command>
        <CommandInput placeholder="Search or jump to…" />
        <CommandList className="max-h-[min(60vh,420px)]">
          <CommandEmpty>{loading ? "Loading…" : "No results."}</CommandEmpty>

          <CommandGroup heading="Actions">
            <CommandItem value="New conversation" keywords={["chat", "ask", "question"]} onSelect={() => run(() => void navigate("/chat"))}>
              <SquarePenIcon />
              New conversation
            </CommandItem>
            <CommandItem value="Upload a dataset" keywords={["file", "csv", "excel", "import"]} onSelect={() => run(() => void navigate("/datasets"))}>
              <UploadIcon />
              Upload a dataset
            </CommandItem>
            {THEMES.map(({ value, label, icon: Icon }) => (
              <CommandItem
                key={value}
                value={`Theme: ${label}`}
                keywords={["theme", "appearance", "dark", "light", "mode"]}
                onSelect={() => run(() => setTheme(value))}
              >
                <Icon />
                Theme: {label}
                {theme === value && <CommandShortcut>Current</CommandShortcut>}
              </CommandItem>
            ))}
            <CommandItem
              value="Toggle theme"
              keywords={["dark", "light", "mode"]}
              onSelect={() => run(() => setTheme(resolvedTheme === "dark" ? "light" : "dark"))}
            >
              {resolvedTheme === "dark" ? <SunIcon /> : <MoonIcon />}
              Switch to {resolvedTheme === "dark" ? "light" : "dark"} theme
            </CommandItem>
          </CommandGroup>

          <CommandSeparator />
          <CommandGroup heading="Go to">
            {items.map((item) => (
              <CommandItem key={item.to} value={`Go to ${item.label}`} keywords={item.keywords} onSelect={() => run(() => void navigate(item.to))}>
                <item.icon />
                {item.label}
              </CommandItem>
            ))}
          </CommandGroup>

          {workspaces.length > 1 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="Switch workspace">
                {workspaces.map((w) => (
                  <CommandItem
                    key={w.id}
                    value={`Workspace ${w.name} ${w.id}`}
                    keywords={["switch", "workspace"]}
                    disabled={w.id === workspaceId}
                    onSelect={() => run(() => switchWorkspace(w.id))}
                  >
                    <BuildingIcon />
                    <span className="truncate">{w.name}</span>
                    <RoleBadge role={w.role} className="ml-auto" />
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}

          {(conversations.data?.items.length ?? 0) > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="Conversations">
                {conversations.data!.items.map((c) => (
                  <CommandItem
                    key={c.id}
                    value={`Conversation ${conversationTitle(c)} ${c.id}`}
                    onSelect={() => run(() => void navigate(`/chat/${c.id}`))}
                  >
                    <MessageSquareIcon />
                    <span className="truncate">{conversationTitle(c)}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}

          {(datasets.data?.items.length ?? 0) > 0 && (
            <>
              <CommandSeparator />
              <CommandGroup heading="Datasets">
                {datasets.data!.items.map((d) => (
                  <CommandItem
                    key={d.id}
                    value={`Dataset ${d.name} ${d.original_filename} ${d.id}`}
                    onSelect={() => run(() => void navigate(`/datasets/${d.id}`))}
                  >
                    <TableIcon />
                    <span className="truncate">{d.name}</span>
                    <span className="ml-auto truncate text-xs text-muted-foreground">{d.status}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            </>
          )}

          {loading && (
            <div className="flex items-center gap-2 px-3 py-2 text-xs text-muted-foreground">
              <Spinner className="size-3.5" />
              Loading conversations and datasets…
            </div>
          )}
        </CommandList>
      </Command>
    </CommandDialog>
  );
}

