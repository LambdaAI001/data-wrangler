import { RotateCcwIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { returnPathFrom, userManager } from "../auth";
import { Button } from "@/components/ui/button";
import { FullScreenStatus } from "@/features/shell/FullScreenStatus";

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
      .then((user) => navigate(returnPathFrom(user.state), { replace: true }))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Sign-in failed."));
  }, [navigate]);

  if (error) {
    return (
      <FullScreenStatus title="Sign-in didn't finish" description={error} busy={false}>
        <Button onClick={() => void navigate("/", { replace: true })}>
          <RotateCcwIcon data-icon="inline-start" />
          Back to sign in
        </Button>
      </FullScreenStatus>
    );
  }
  return <FullScreenStatus title="Signing you in…" description="Setting up your workspace." />;
}
