import { ApiError } from "../api/client";
import { ui } from "../ui";

/** Shows an API error's user-safe message (and its request id, for support). */
export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  const message = error instanceof Error ? error.message : "Something went wrong.";
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <div className={ui.error} role="alert">
      {message}
      {requestId && <span className={ui.muted}> (request {requestId})</span>}
    </div>
  );
}
