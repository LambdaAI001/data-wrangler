import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { userManager } from "../auth";

/** Keycloak redirects here after sign-in; finish the code exchange and go to the app. */
export function CallbackPage() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const handled = useRef(false); // StrictMode runs effects twice in development

  useEffect(() => {
    if (handled.current) return;
    handled.current = true;
    userManager
      .signinRedirectCallback()
      .then(() => navigate("/chat", { replace: true }))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Sign-in failed."));
  }, [navigate]);

  return <div className="mx-auto my-[15vh] max-w-md space-y-3 text-center">{error ? `Sign-in failed: ${error}` : "Signing in…"}</div>;
}
