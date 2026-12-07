import {
  CheckIcon,
  ChevronsUpDownIcon,
  LogOutIcon,
  MonitorIcon,
  MoonIcon,
  SearchIcon,
  SquarePenIcon,
  SunIcon,
} from "lucide-react";
import { Link, NavLink, useLocation } from "react-router";

import type { Me, Workspace } from "../../api/types";
import { useSession } from "../../auth";
import { useSwitchWorkspace } from "../../hooks";
import { Avatar, AvatarFallback } from "@/components/ui/avatar";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarRail,
  useSidebar,
} from "@/components/ui/sidebar";
import { RecentConversations } from "@/features/chat/ConversationSidebar";
import { type Theme, useTheme } from "@/lib/theme";
import { BellaMark } from "./Mascot";
import { isActivePath, type NavItem } from "./nav";
import { RoleBadge } from "./RoleBadge";

export const THEMES: { value: Theme; label: string; icon: typeof SunIcon }[] = [
  { value: "system", label: "System", icon: MonitorIcon },
  { value: "light", label: "Light", icon: SunIcon },
  { value: "dark", label: "Dark", icon: MoonIcon },
];

/** Up to two initials from a name or email, for the avatar. */
export function initials(name: string | null | undefined, email: string | null | undefined): string {
  const source = (name ?? "").trim() || (email ?? "").split("@")[0] || "?";
  const parts = source.split(/[\s._-]+/).filter(Boolean);
  const letters = parts.length > 1 ? `${parts[0]![0]}${parts.at(-1)![0]}` : source.slice(0, 2);
  return letters.toUpperCase();
}

export const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

interface AppSidebarProps {
  me: Me | undefined;
  workspace: Workspace | null;
  items: NavItem[];
  onOpenPalette: () => void;
}

/** One row of the sidebar: plain text and icon, a soft pill when hovered or current. */
export const SIDEBAR_ROW =
  "h-9 gap-3 rounded-full px-3 text-sm text-sidebar-foreground/90 [&_svg]:size-[1.125rem] data-active:font-medium";

export function AppSidebar({ me, workspace, items, onOpenPalette }: AppSidebarProps) {
  const { pathname } = useLocation();
  const { isMobile, setOpenMobile } = useSidebar();
  const closeOnMobile = () => {
    if (isMobile) setOpenMobile(false);
  };
  const openSearch = () => {
    closeOnMobile();
    onOpenPalette();
  };
  const shortcut = isMac ? "⌘K" : "Ctrl K";

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader className="gap-3 px-3 pt-3">
        <div className="flex h-9 items-center gap-1 group-data-[collapsible=icon]:justify-center">
          <Link
            to="/chat"
            onClick={closeOnMobile}
            className="flex min-w-0 flex-1 items-center gap-2.5 rounded-full px-1 py-0.5 outline-hidden focus-visible:ring-2 focus-visible:ring-sidebar-ring group-data-[collapsible=icon]:flex-none group-data-[collapsible=icon]:px-0"
            aria-label="Bella home"
          >
            <BellaMark className="size-7" />
            <span className="truncate text-lg font-semibold tracking-tight group-data-[collapsible=icon]:hidden">
              Bella
            </span>
          </Link>
          <button
            type="button"
            onClick={openSearch}
            title={`Search (${shortcut})`}
            aria-label="Search"
            aria-keyshortcuts={isMac ? "Meta+K" : "Control+K"}
            className="flex size-9 shrink-0 items-center justify-center rounded-full text-sidebar-foreground/70 outline-hidden hover:bg-sidebar-accent hover:text-sidebar-accent-foreground focus-visible:ring-2 focus-visible:ring-sidebar-ring group-data-[collapsible=icon]:hidden [&_svg]:size-[1.125rem]"
          >
            <SearchIcon />
          </button>
        </div>
        <SidebarMenu className="gap-0.5">
          <SidebarMenuItem>
            <SidebarMenuButton
              asChild
              tooltip="New chat"
              isActive={pathname === "/chat"}
              className={SIDEBAR_ROW}
            >
              <Link to="/chat" onClick={closeOnMobile}>
                <SquarePenIcon />
                <span>New chat</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
          <SidebarMenuItem className="hidden group-data-[collapsible=icon]:block">
            <SidebarMenuButton tooltip={`Search (${shortcut})`} onClick={openSearch} className={SIDEBAR_ROW}>
              <SearchIcon />
              <span>Search</span>
            </SidebarMenuButton>
          </SidebarMenuItem>
          {items
            .filter((item) => item.to !== "/chat")
            .map((item) => {
              const active = isActivePath(pathname, item.to);
              return (
                <SidebarMenuItem key={item.to}>
                  <SidebarMenuButton asChild isActive={active} tooltip={item.label} className={SIDEBAR_ROW}>
                    <NavLink to={item.to} onClick={closeOnMobile} aria-current={active ? "page" : undefined}>
                      <item.icon />
                      <span>{item.label}</span>
                    </NavLink>
                  </SidebarMenuButton>
                </SidebarMenuItem>
              );
            })}
        </SidebarMenu>
      </SidebarHeader>

      <SidebarContent className="px-1">
        <RecentConversations onNavigate={closeOnMobile} />
      </SidebarContent>

      <SidebarFooter className="px-3 pb-3">
        <UserMenu me={me} workspace={workspace} />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  );
}

function UserMenu({ me, workspace }: { me: Me | undefined; workspace: Workspace | null }) {
  const { user, signOut } = useSession();
  const switchWorkspace = useSwitchWorkspace();
  const workspaces = me?.workspaces ?? [];
  const { theme, setTheme } = useTheme();
  const { isMobile } = useSidebar();
  const name = me?.name ?? user?.profile.name ?? null;
  const email = me?.email ?? user?.profile.email ?? null;
  const letters = initials(name, email);

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton
              size="lg"
              tooltip={name ?? email ?? "Account"}
              aria-label="Account menu"
              className="h-12 gap-3 rounded-xl px-2 data-[state=open]:bg-sidebar-accent"
            >
              <Avatar className="size-8">
                <AvatarFallback className="bg-brand text-xs font-semibold text-brand-foreground">
                  {letters}
                </AvatarFallback>
              </Avatar>
              <span className="flex min-w-0 flex-1 flex-col leading-tight">
                <span className="truncate text-sm font-medium">{name ?? email ?? "Signed in"}</span>
                {workspace && (
                  <span className="truncate text-xs text-muted-foreground">{workspace.name}</span>
                )}
              </span>
              <ChevronsUpDownIcon className="ml-auto text-muted-foreground" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            className="w-(--radix-dropdown-menu-trigger-width) min-w-64"
            side={isMobile ? "top" : "right"}
            align="end"
            sideOffset={4}
          >
            <DropdownMenuLabel className="font-normal">
              <div className="flex flex-col gap-0.5">
                <span className="truncate text-sm font-medium text-foreground">{name ?? "Signed in"}</span>
                {email && <span className="truncate text-xs text-muted-foreground">{email}</span>}
              </div>
            </DropdownMenuLabel>
            <DropdownMenuSeparator />
            {workspaces.length > 0 && (
              <>
                <DropdownMenuLabel>Workspaces</DropdownMenuLabel>
                <DropdownMenuGroup>
                  {workspaces.map((w) => (
                    <DropdownMenuItem
                      key={w.id}
                      onSelect={() => switchWorkspace(w.id)}
                      className="gap-2"
                      aria-label={`Workspace: ${w.name}${w.id === workspace?.id ? " (current)" : ""}`}
                    >
                      <span className="flex size-6 shrink-0 items-center justify-center rounded-md border bg-background text-[0.7rem] font-semibold">
                        {w.name.slice(0, 1).toUpperCase()}
                      </span>
                      <span className="min-w-0 flex-1 truncate">{w.name}</span>
                      <RoleBadge role={w.role} />
                      <CheckIcon className={w.id === workspace?.id ? "text-primary" : "invisible"} />
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuGroup>
                <DropdownMenuSeparator />
              </>
            )}
            <DropdownMenuLabel>Theme</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={theme} onValueChange={(v) => setTheme(v as Theme)}>
              {THEMES.map(({ value, label, icon: Icon }) => (
                <DropdownMenuRadioItem key={value} value={value}>
                  <Icon />
                  {label}
                </DropdownMenuRadioItem>
              ))}
            </DropdownMenuRadioGroup>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => void signOut()}>
              <LogOutIcon />
              Sign out
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
