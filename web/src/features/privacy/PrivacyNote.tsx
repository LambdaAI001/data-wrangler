/** The quiet reassurance under the composer, opening "How Bella protects your data". */
import { CheckIcon, ShieldCheckIcon, XIcon } from "lucide-react";

import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { cn } from "@/lib/utils";

import { usePrivacyPolicy } from "./policy";

export function PrivacyNote({ className }: { className?: string }) {
  const policy = usePrivacyPolicy();
  if (policy.data && !policy.data.enabled) return null;

  return (
    <Popover>
      <PopoverTrigger
        className={cn(
          "inline-flex items-center gap-1 rounded-sm text-[0.7rem] text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring",
          className,
        )}
      >
        <ShieldCheckIcon className="size-3 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
        <span>
          Personal data is masked with <span className="font-medium">Presidio</span> before it reaches the AI model
        </span>
      </PopoverTrigger>
      <PopoverContent side="top" className="w-[22rem] space-y-3 text-sm">
        <div className="flex items-start gap-2.5">
          <span className="flex size-8 shrink-0 items-center justify-center rounded-full bg-emerald-50 dark:bg-emerald-400/10">
            <ShieldCheckIcon className="size-4 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
          </span>
          <div>
            <p className="font-semibold">How Bella protects your data</p>
            <p className="text-xs leading-relaxed text-muted-foreground">
              Your data is analysed on Britam&apos;s servers. Before any text is sent to the AI model,
              Presidio replaces personal data with placeholders, and Bella puts the real values back
              in the answer. The AI provider never receives them.
            </p>
          </div>
        </div>
        {policy.data && (
          <div className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-3">
            <section aria-label="Masked">
              <h3 className="mb-1 text-xs font-medium text-muted-foreground">Always masked</h3>
              <ul className="m-0 list-none space-y-0.5 p-0 text-xs">
                {policy.data.masked.map((entity) => (
                  <li key={entity.type} className="flex items-center gap-1.5">
                    <CheckIcon className="size-3 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                    {entity.label}
                  </li>
                ))}
              </ul>
            </section>
            <section aria-label="Not masked">
              <h3 className="mb-1 text-xs font-medium text-muted-foreground">Kept for analysis</h3>
              <ul className="m-0 list-none space-y-0.5 p-0 text-xs">
                {policy.data.not_masked.map((item) => (
                  <li key={item} className="flex items-center gap-1.5 text-muted-foreground">
                    <XIcon className="size-3 shrink-0" aria-hidden="true" />
                    {item}
                  </li>
                ))}
              </ul>
            </section>
          </div>
        )}
        <p className="border-t pt-2 text-[0.7rem] text-muted-foreground">
          Each answer shows how many values were masked; expand its steps to see exactly what the AI saw.
        </p>
      </PopoverContent>
    </Popover>
  );
}
