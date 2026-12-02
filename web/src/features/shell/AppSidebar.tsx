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

export function AppSidebar({ me, workspace, items, onOpenPalette }: AppSidebarProps) {
  const { pathname } = useLocation();
  const { isMobile, setOpenMobile } = useSidebar();
  const closeOnMobile = () => {
    if (isMobile) setOpenMobile(false);
  };

  return (
    <Sidebar collapsible="icon">
      <SidebarHeader className="gap-2">
        <Link
          to="/chat"
          onClick={closeOnMobile}
          className="flex items-center gap-2.5 rounded-md px-1 py-1 outline-hidden focus-visible:ring-2 focus-visible:ring-sidebar-ring group-data-[collapsible=icon]:px-0"
          aria-label="Bella home"
        >
          <BellaMark />
          <span className="flex min-w-0 flex-col leading-tight group-data-[collapsible=icon]:hidden">
            <span className="text-[0.95rem] font-semibold tracking-tight">Bella</span>
            <span className="text-[0.7rem] text-muted-foreground">Britam AI Data Analyst</span>
          </span>
        </Link>
        {me && me.workspaces.length > 0 && workspace && (
          <WorkspaceSwitcher workspaces={me.workspaces} current={workspace} />
        )}
        <SidebarMenu className="mt-1">
          <SidebarMenuItem>
            <SidebarMenuButton
              asChild
              variant="outline"
              tooltip="New chat"
              isActive={pathname === "/chat"}
              className="h-9 rounded-full border border-sidebar-border bg-background font-medium shadow-xs data-[active=true]:bg-background data-[active=true]:text-sidebar-foreground"
            >
              <Link to="/chat" onClick={closeOnMobile}>
                <SquarePenIcon />
                <span>New chat</span>
              </Link>
            </SidebarMenuButton>
          </SidebarMenuItem>
        </SidebarMenu>
        <SidebarMenu>
          <SidebarMenuItem>
            <SidebarMenuButton
              tooltip="Search"
              onClick={() => {
                closeOnMobile();
                onOpenPalette();
              }}
            >
              <SearchIcon />
              <span>Search</span>
              <kbd className="ml-auto rounded border bg-background px-1.5 font-mono text-[0.65rem] text-muted-foreground group-data-[collapsible=icon]:hidden">
                {isMac ? "⌘K" : "Ctrl K"}
              </kbd>
            </SidebarMenuButton>
          </SidebarMenuItem>
          {items
            .filter((item) => item.to !== "/chat")
            .map((item) => {
              const active = isActivePath(pathname, item.to);
              return (
                <SidebarMenuItem key={item.to}>
                  <SidebarMenuButton asChild isActive={active} tooltip={item.label}>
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

      <div aria-hidden="true" className="mx-3 h-px shrink-0 bg-sidebar-border group-data-[collapsible=icon]:hidden" />

      <SidebarContent>
        <RecentConversations onNavigate={closeOnMobile} />
      </SidebarContent>

      <SidebarFooter>
        <UserMenu me={me} />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  );
}

function WorkspaceSwitcher({ workspaces, current }: { workspaces: Workspace[]; current: Workspace }) {
  const switchWorkspace = useSwitchWorkspace();
  const { isMobile } = useSidebar();
  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <SidebarMenuButton
              size="lg"
              tooltip={`Workspace: ${current.name}`}
              aria-label={`Workspace: ${current.name}. Switch workspace`}
              className="border bg-background shadow-xs data-[state=open]:bg-sidebar-accent group-data-[collapsible=icon]:border-0 group-data-[collapsible=icon]:shadow-none"
            >
              <span className="flex size-6 shrink-0 items-center justify-center rounded-md bg-brand text-[0.7rem] font-semibold text-brand-foreground">
                {current.name.slice(0, 1).toUpperCase()}
              </span>
              <span className="flex min-w-0 flex-1 flex-col leading-tight">
                <span className="truncate text-sm font-medium">{current.name}</span>
                <span className="truncate text-[0.7rem] text-muted-foreground capitalize">
                  {current.role}
                </span>
              </span>
              <ChevronsUpDownIcon className="ml-auto text-muted-foreground" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            className="w-(--radix-dropdown-menu-trigger-width) min-w-64"
            align="start"
            side={isMobile ? "bottom" : "right"}
            sideOffset={4}
          >
            <DropdownMenuLabel>Workspaces</DropdownMenuLabel>
            <DropdownMenuGroup>
              {workspaces.map((w) => (
                <DropdownMenuItem key={w.id} onSelect={() => switchWorkspace(w.id)} className="gap-2">
                  <span className="flex size-6 shrink-0 items-center justify-center rounded-md border bg-background text-[0.7rem] font-semibold">
                    {w.name.slice(0, 1).toUpperCase()}
                  </span>
                  <span className="min-w-0 flex-1 truncate">{w.name}</span>
                  <RoleBadge role={w.role} />
                  <CheckIcon
                    className={w.id === current.id ? "text-primary" : "invisible"}
                    aria-label={w.id === current.id ? "Current workspace" : undefined}
                  />
                </DropdownMenuItem>
              ))}
            </DropdownMenuGroup>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}

function UserMenu({ me }: { me: Me | undefined }) {
  const { user, signOut } = useSession();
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
              className="data-[state=open]:bg-sidebar-accent"
            >
              <Avatar className="size-8 rounded-lg">
                <AvatarFallback className="rounded-lg bg-brand/10 text-xs font-semibold text-brand">
                  {letters}
                </AvatarFallback>
              </Avatar>
              <span className="flex min-w-0 flex-1 flex-col leading-tight">
                <span className="truncate text-sm font-medium">{name ?? email ?? "Signed in"}</span>
                {name && email && (
                  <span className="truncate text-[0.7rem] text-muted-foreground">{email}</span>
                )}
              </span>
              <ChevronsUpDownIcon className="ml-auto text-muted-foreground" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent
            className="w-(--radix-dropdown-menu-trigger-width) min-w-60"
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
