import { CheckIcon, CircleAlertIcon, CopyIcon } from "lucide-react";
import { useState } from "react";

import { ApiError } from "../api/client";
import { cn } from "@/lib/utils";

/** The user-safe message and (for API errors) the request id of an error. */
export function describeError(error: unknown): { message: string; requestId: string | null } {
  const message =
    error instanceof Error && error.message ? error.message : "Something went wrong.";
  const requestId = error instanceof ApiError ? error.requestId : null;
  return { message, requestId };
}

/** Shows an API error's user-safe message, with its request id copyable for support. */
export function ErrorNotice({ error, className }: { error: unknown; className?: string }) {
  const [copied, setCopied] = useState(false);
  if (!error) return null;
  const { message, requestId } = describeError(error);

  async function copy(id: string) {
    try {
      await navigator.clipboard.writeText(id);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard can be unavailable (insecure origin, denied); the id stays selectable.
    }
  }

  return (
    <div
      role="alert"
      className={cn(
        "my-3 grid grid-cols-[auto_1fr] items-start gap-x-2.5 gap-y-1 rounded-lg border border-destructive/30 bg-destructive/5 px-3.5 py-3 text-sm text-destructive dark:bg-destructive/10",
        className,
      )}
    >
      <CircleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p className="min-w-0 font-medium wrap-break-word">{message}</p>
      {requestId && (
        <p className="col-start-2 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          <span>Request ID</span>
          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-[0.7rem] select-all">
            {requestId}
          </code>
          <button
            type="button"
            onClick={() => void copy(requestId)}
            className="inline-flex size-6 items-center justify-center rounded-md hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
            aria-label={copied ? "Request ID copied" : "Copy request ID"}
          >
            {copied ? (
              <CheckIcon className="size-3.5" aria-hidden="true" />
            ) : (
              <CopyIcon className="size-3.5" aria-hidden="true" />
            )}
          </button>
        </p>
      )}
    </div>
  );
}
