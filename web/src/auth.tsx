/**
 * Sign-in with Keycloak (authorization code flow with PKCE, via oidc-client-ts), and the
 * selected workspace. Tokens live in sessionStorage: they end with the browser tab and
 * are not shared with other tabs or kept on disk the way localStorage would.
 */

import { User, UserManager, WebStorageStateStore } from "oidc-client-ts";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import { configureClient } from "./api/client";
import { config } from "./config";

export const userManager = new UserManager({
  authority: config.oidcAuthority,
  client_id: config.oidcClientId,
  redirect_uri: `${window.location.origin}/callback`,
  post_logout_redirect_uri: window.location.origin,
  response_type: "code",
  scope: "openid profile email",
  automaticSilentRenew: true,
  userStore: new WebStorageStateStore({ store: window.sessionStorage }),
});

const WORKSPACE_KEY = "bella.workspace";

interface Session {
  user: User | null;
  loading: boolean;
  isPlatformAdmin: boolean;
  workspaceId: string | null;
  selectWorkspace: (id: string) => void;
  signIn: () => Promise<void>;
  signOut: () => Promise<void>;
}

const SessionContext = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [workspaceId, setWorkspaceId] = useState<string | null>(
    () => window.localStorage.getItem(WORKSPACE_KEY), // an id, not a secret
  );

  useEffect(() => {
    void userManager.getUser().then((stored) => {
      setUser(stored && !stored.expired ? stored : null);
      setLoading(false);
    });
    const onLoaded = (loaded: User) => setUser(loaded);
    const onUnloaded = () => setUser(null);
    userManager.events.addUserLoaded(onLoaded);
    userManager.events.addUserUnloaded(onUnloaded);
    return () => {
      userManager.events.removeUserLoaded(onLoaded);
      userManager.events.removeUserUnloaded(onUnloaded);
    };
  }, []);

  useEffect(() => {
    configureClient({
      getToken: async () => {
        const current = await userManager.getUser();
        return current && !current.expired ? current.access_token : null;
      },
      getWorkspaceId: () => window.localStorage.getItem(WORKSPACE_KEY),
    });
  }, []);

  const selectWorkspace = useCallback((id: string) => {
    window.localStorage.setItem(WORKSPACE_KEY, id);
    setWorkspaceId(id);
  }, []);

  const value = useMemo<Session>(
    () => ({
      user,
      loading,
      isPlatformAdmin: user ? realmRoles(user.access_token).includes(config.platformAdminRole) : false,
      workspaceId,
      selectWorkspace,
      // Remember the page the visitor asked for, so a deep link survives the sign-in.
      signIn: () =>
        userManager.signinRedirect({
          state: { returnTo: `${window.location.pathname}${window.location.search}` },
        }),
      signOut: () => userManager.signoutRedirect(),
    }),
    [user, loading, workspaceId, selectWorkspace],
  );
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

/**
 * Where to go after sign-in: the in-app path saved in the sign-in state, or /chat. Only plain
 * same-origin paths are accepted (never "//host" or a URL), so the state cannot redirect away.
 */
export function returnPathFrom(state: unknown): string {
  if (typeof state !== "object" || state === null || !("returnTo" in state)) return "/chat";
  const path = (state as { returnTo: unknown }).returnTo;
  if (typeof path !== "string" || !path.startsWith("/") || path.startsWith("//") || path.includes("\\")) {
    return "/chat";
  }
  if (path === "/" || path.startsWith("/callback")) return "/chat";
  return path;
}

export function useSession(): Session {
  const session = useContext(SessionContext);
  if (!session) throw new Error("useSession must be used inside SessionProvider");
  return session;
}

/**
 * Realm roles from the access token, only to decide what to show: the API enforces
 * every permission itself, so a tampered token gains nothing.
 */
export function realmRoles(accessToken: string): string[] {
  try {
    const payload = accessToken.split(".")[1] ?? "";
    const json = JSON.parse(atob(payload.replace(/-/g, "+").replace(/_/g, "/"))) as {
      realm_access?: { roles?: unknown };
    };
    const roles = json.realm_access?.roles;
    return Array.isArray(roles) ? roles.filter((r): r is string => typeof r === "string") : [];
  } catch {
    return [];
  }
}
