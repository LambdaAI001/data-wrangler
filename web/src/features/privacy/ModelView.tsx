/** A tool output in two views: what the user sees, and what the AI model saw (masked). */
import { EyeIcon, ShieldCheckIcon } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import { splitPlaceholders } from "./policy";
import { usePrivacyValues } from "./PrivacyContext";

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

/** Text with each placeholder highlighted; hover or focus one to see what it stands for. */
export function HighlightedPlaceholders({ text }: { text: string }) {
  const shared = usePrivacyValues();
  return (
    <>
      {splitPlaceholders(text).map((part, index) => {
        if (!part.placeholder) return <span key={index}>{part.text}</span>;
        const value = shared?.byToken.get(part.text);
        const mark = (
          <mark
            tabIndex={value ? 0 : undefined}
            className="rounded bg-emerald-600/15 px-0.5 text-emerald-900 outline-none focus-visible:ring-2 focus-visible:ring-ring dark:bg-emerald-400/20 dark:text-emerald-200"
          >
            {part.text}
          </mark>
        );
        if (!value) return <span key={index}>{mark}</span>;
        return (
          <Tooltip key={index}>
            <TooltipTrigger asChild>{mark}</TooltipTrigger>
            <TooltipContent>
              {part.text} = <span className="font-medium">{value}</span>
            </TooltipContent>
          </Tooltip>
        );
      })}
    </>
  );
}

/** The masked output, with each placeholder highlighted. */
export function MaskedOutput({ text }: { text: string }) {
  return (
    <pre
      aria-label="Output as the AI model saw it"
      className="max-h-72 overflow-auto rounded-md border border-emerald-600/20 bg-emerald-50/40 px-3 py-2 font-mono text-xs break-words whitespace-pre-wrap dark:border-emerald-400/20 dark:bg-emerald-400/5"
    >
      <HighlightedPlaceholders text={text} />
    </pre>
  );
}
