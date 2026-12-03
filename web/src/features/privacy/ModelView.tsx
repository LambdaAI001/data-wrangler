/** A tool output in two views: what the user sees, and what the AI model saw (masked). */
import { EyeIcon, ShieldCheckIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import { cn } from "@/lib/utils";

import { splitPlaceholders } from "./policy";

type View = "user" | "model";

export function ModelViewSwitch({
  modelOutput,
  children,
}: {
  modelOutput: string | undefined;
  /** The user's own view of the output. */
  children: ReactNode;
}) {
  const [view, setView] = useState<View>("user");
  if (!modelOutput) return <>{children}</>;

  return (
    <div className="space-y-1.5">
      <div role="tablist" aria-label="Output view" className="inline-flex rounded-md border bg-muted/40 p-0.5 text-xs">
        <ViewTab active={view === "user"} onClick={() => setView("user")} icon={<EyeIcon />}>
          Your view
        </ViewTab>
        <ViewTab active={view === "model"} onClick={() => setView("model")} icon={<ShieldCheckIcon />}>
          What the AI saw
        </ViewTab>
      </div>
      {view === "user" ? children : <MaskedOutput text={modelOutput} />}
    </div>
  );
}

function ViewTab({
  active,
  onClick,
  icon,
  children,
}: {
  active: boolean;
  onClick: () => void;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1 rounded-[5px] px-2 py-0.5 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring [&_svg]:size-3",
        active ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
      )}
    >
      {icon}
      {children}
    </button>
  );
}

/** The masked output, with each placeholder highlighted. */
export function MaskedOutput({ text }: { text: string }) {
  return (
    <pre
      aria-label="Output as the AI model saw it"
      className="max-h-72 overflow-auto rounded-md border border-emerald-600/20 bg-emerald-50/40 px-3 py-2 font-mono text-xs break-words whitespace-pre-wrap dark:border-emerald-400/20 dark:bg-emerald-400/5"
    >
      {splitPlaceholders(text).map((part, index) =>
        part.placeholder ? (
          <mark
            key={index}
            className="rounded bg-emerald-600/15 px-0.5 text-emerald-900 dark:bg-emerald-400/20 dark:text-emerald-200"
          >
            {part.text}
          </mark>
        ) : (
          <span key={index}>{part.text}</span>
        ),
      )}
    </pre>
  );
}
