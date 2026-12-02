import { SearchIcon } from "lucide-react";
import { Suspense, useCallback, useEffect, useState } from "react";
import { Outlet, useLocation } from "react-router";

import { useSession } from "../auth";
import { useMe, useWorkspace } from "../hooks";
import { Button } from "@/components/ui/button";
import { Separator } from "@/components/ui/separator";
import { Spinner } from "@/components/ui/spinner";
import { SidebarInset, SidebarProvider, SidebarTrigger } from "@/components/ui/sidebar";
import { AppSidebar, isMac } from "@/features/shell/AppSidebar";
import { CommandPalette, usePaletteShortcut } from "@/features/shell/CommandPalette";
import { FullScreenStatus } from "@/features/shell/FullScreenStatus";
import { isActivePath, navItems } from "@/features/shell/nav";
import { EmptyState, Page } from "@/features/shell/page";
import { SignInScreen } from "@/features/shell/SignInScreen";
import { ErrorNotice } from "./ErrorNotice";

/** Reads the sidebar's saved open/collapsed state (shadcn stores it in a cookie). */
function sidebarDefaultOpen(): boolean {
  return !/(?:^|;\s*)sidebar_state=false/.test(document.cookie);
}

export function Layout() {
  const { user, loading, signIn, isPlatformAdmin, selectWorkspace } = useSession();
  const me = useMe();
  const { workspace, role } = useWorkspace();
  const { pathname } = useLocation();
  const [paletteOpen, setPaletteOpen] = useState(false);
  const togglePalette = useCallback(
    (update: (open: boolean) => boolean) => setPaletteOpen(update),
    [],
  );
  usePaletteShortcut(togglePalette);

  // Keep the stored selection valid (first visit, or removed from a workspace).
  useEffect(() => {
    if (workspace) selectWorkspace(workspace.id);
  }, [workspace, selectWorkspace]);

  if (loading) return <FullScreenStatus title="Loading Bella…" />;
  if (!user) return <SignInScreen onSignIn={signIn} />;
  if (me.isPending) return <FullScreenStatus title="Loading your workspaces…" />;

  const items = navItems(role, isPlatformAdmin);
  const current = items.find((item) => isActivePath(pathname, item.to));

  return (
    <SidebarProvider defaultOpen={sidebarDefaultOpen()} className="h-svh overflow-hidden">
      <AppSidebar
        me={me.data}
        workspace={workspace}
        items={items}
        onOpenPalette={() => setPaletteOpen(true)}
      />
      <SidebarInset className="min-h-0 min-w-0 overflow-hidden">
        {!isActivePath(pathname, "/chat") && (
        <header className="flex h-12 shrink-0 items-center gap-2 border-b bg-background/80 px-3 backdrop-blur supports-backdrop-filter:bg-background/70">
          <SidebarTrigger aria-label="Toggle navigation" />
          <Separator orientation="vertical" className="mx-1 h-4 data-vertical:self-center" />
          <span className="min-w-0 truncate text-sm font-medium">{current?.label ?? "Bella"}</span>
          {workspace && (
            <span className="hidden min-w-0 truncate text-sm text-muted-foreground sm:inline">
              <span aria-hidden="true" className="mx-1.5">/</span>
              {workspace.name}
            </span>
          )}
          <Button
            variant="outline"
            size="sm"
            className="ml-auto gap-2 text-muted-foreground"
            onClick={() => setPaletteOpen(true)}
            aria-label="Open command palette"
            aria-keyshortcuts={isMac ? "Meta+K" : "Control+K"}
          >
            <SearchIcon />
            <span className="hidden sm:inline">Search</span>
            <kbd className="hidden rounded border bg-muted px-1.5 font-mono text-[0.65rem] sm:inline">
              {isMac ? "⌘K" : "Ctrl K"}
            </kbd>
          </Button>
        </header>
        )}
        <div className="flex min-h-0 flex-1 flex-col">
          {me.error ? (
            <Page>
              <ErrorNotice error={me.error} />
            </Page>
          ) : workspace ? (
            <Suspense fallback={<PageFallback />}>
              <Outlet />
            </Suspense>
          ) : (
            <Page>
              <EmptyState
                title="No workspace yet"
                description="You are signed in but not a member of any workspace. Ask a workspace owner to add you by email."
              />
            </Page>
          )}
        </div>
      </SidebarInset>
      <CommandPalette
        open={paletteOpen}
        onOpenChange={setPaletteOpen}
        items={items}
        workspaces={me.data?.workspaces ?? []}
        currentWorkspace={workspace}
      />
    </SidebarProvider>
  );
}

function PageFallback() {
  return (
    <div className="flex flex-1 items-center justify-center text-muted-foreground">
      <Spinner className="size-5" />
    </div>
  );
}
