/** The smallest group of people whose figures Bella may see (owners can change it). */
import { useQueryClient } from "@tanstack/react-query";
import { UsersIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { Workspace } from "@/api/types";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";

export const MAX_GROUP_SIZE = 100;

export type GroupSizeParse = { ok: true; size: number } | { ok: false; error: string };

/** A whole number from 0 (off) to 100. */
export function parseGroupSize(text: string): GroupSizeParse {
  const cleaned = text.trim();
  if (!/^\d+$/.test(cleaned)) return { ok: false, error: "Enter a whole number from 0 to 100." };
  const size = Number(cleaned);
  if (size > MAX_GROUP_SIZE) return { ok: false, error: "The largest minimum is 100." };
  return { ok: true, size };
}

/** What applies, in words: the workspace's own minimum, else the deployment's default. */
export function groupSizeSummary(own: number | null, fallback: number): string {
  const size = own ?? fallback;
  const source = own === null ? "Bella's default" : "set for this workspace";
  if (size === 0) return `Off (${source}): Bella sees figures for groups of any size.`;
  return (
    `Figures computed from fewer than ${size} rows of data about people are hidden from ` +
    `Bella (${source}), so no one in a small group can be singled out.`
  );
}

interface SmallGroupsProps {
  workspace: Workspace;
  /** The deployment's default; undefined while loading. */
  fallback: number | undefined;
  isOwner: boolean;
}

export function SmallGroups({ workspace, fallback, isOwner }: SmallGroupsProps) {
  const queryClient = useQueryClient();
  const own = workspace.min_group_size;
  const [text, setText] = useState(own === null ? "" : String(own));
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const parsed = parseGroupSize(text);

  async function save(size: number | null) {
    setPending(true);
    setError(null);
    try {
      await api(`/api/v1/workspaces/${workspace.id}`, {
        method: "PATCH",
        body: JSON.stringify({ min_group_size: size }),
      });
      if (size === null) setText("");
      toast.success(size === null ? "Using Bella's default" : "Minimum group size saved");
      await queryClient.invalidateQueries({ queryKey: ["me"] });
    } catch (e) {
      setError(e);
    } finally {
      setPending(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    if (parsed.ok) void save(parsed.size);
  }

  return (
    <section className="rounded-xl border bg-card p-4" aria-labelledby="small-groups">
      <h2 id="small-groups" className="flex items-center gap-2 text-sm font-semibold">
        <UsersIcon className="size-4 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
        Small groups
      </h2>
      {fallback === undefined ? (
        <Skeleton className="mt-2 h-5 w-full" />
      ) : (
        <p className="mt-1 text-sm text-muted-foreground">{groupSizeSummary(own, fallback)}</p>
      )}
      {isOwner && (
        <form onSubmit={submit} className="mt-3 flex flex-wrap items-end gap-2">
          <div className="space-y-1">
            <Label htmlFor="min-group-size">Minimum group size</Label>
            <Input
              id="min-group-size"
              inputMode="numeric"
              className="w-28"
              placeholder={fallback === undefined ? undefined : String(fallback)}
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-invalid={text !== "" && !parsed.ok}
              aria-describedby="min-group-size-help"
            />
          </div>
          <Button type="submit" disabled={pending || !parsed.ok || parsed.size === own}>
            {pending && <Spinner />}
            Save
          </Button>
          {own !== null && (
            <Button type="button" variant="ghost" disabled={pending} onClick={() => void save(null)}>
              Use default
            </Button>
          )}
          <p id="min-group-size-help" className="w-full text-xs text-muted-foreground">
            {text !== "" && !parsed.ok ? parsed.error : "0 turns this off. Applies to new answers."}
          </p>
        </form>
      )}
      <ErrorNotice error={error} />
    </section>
  );
}
