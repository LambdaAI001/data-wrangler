import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { CheckIcon, DatabaseIcon, MessagesSquareIcon, SparklesIcon } from "lucide-react";
import { motion } from "motion/react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { DatasetDetail } from "@/api/types";
import { Suggestion, Suggestions } from "@/components/ai-elements/suggestion";
import { Button } from "@/components/ui/button";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

import { Composer } from "./Composer";
import { useReadyDatasets } from "./ConversationView";
import { BellaHero } from "./Mascot";
import { suggestQuestions, type ProfiledDataset } from "./suggestions";

/** How many datasets' profiles feed the starter questions. */
const PROFILE_LIMIT = 3;

export interface NewChatProps {
  onOpenList?: () => void;
}

/** The welcome screen: Bella, a dataset picker, starter questions and the composer. */
export function NewChat({ onOpenList }: NewChatProps) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const datasets = useReadyDatasets();
  const [selected, setSelected] = useState<string[]>([]);
  const ready = datasets.data ?? [];
  const scope = selected.length > 0 ? ready.filter((d) => selected.includes(d.id)) : ready;

  const profileIds = scope.slice(0, PROFILE_LIMIT).map((d) => d.id);
  const profiles = useQueries({
    queries: profileIds.map((id) => ({
      queryKey: ["dataset", id],
      queryFn: () => api<DatasetDetail>(`/api/v1/datasets/${id}`),
      staleTime: 5 * 60_000,
    })),
  });
  const profiled: ProfiledDataset[] = profiles.flatMap((q) =>
    q.data?.profile ? [{ name: q.data.name, columns: q.data.profile.columns }] : [],
  );
  const profilesLoading = profiles.some((q) => q.isPending);
  const suggestions = suggestQuestions(profiled, 4);

  const create = useMutation({
    mutationFn: () =>
      api<{ id: string }>("/api/v1/conversations", {
        method: "POST",
        body: JSON.stringify({ dataset_ids: selected }),
      }),
  });

  function start(question: string) {
    if (create.isPending) return;
    create.mutate(undefined, {
      onSuccess: (created) => {
        void queryClient.invalidateQueries({ queryKey: ["conversations"] });
        void navigate(`/chat/${created.id}`, { state: { question } });
      },
      onError: (error) => {
        toast.error("Could not start the conversation", {
          description: error instanceof Error ? error.message : undefined,
        });
      },
    });
  }

  function toggle(id: string) {
    setSelected((list) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]));
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      {onOpenList && (
        <div className="flex h-12 shrink-0 items-center px-3 md:hidden">
          <Button type="button" variant="ghost" size="icon-sm" onClick={onOpenList} aria-label="Show conversations">
            <MessagesSquareIcon />
          </Button>
        </div>
      )}
      <ScrollArea className="min-h-0 flex-1">
        <div className="mx-auto flex w-full max-w-2xl flex-col items-center px-4 pt-8 pb-10 sm:pt-14">
          <motion.div
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.35, ease: "easeOut" }}
            className="flex flex-col items-center text-center"
          >
            <BellaHero />
            <h1 className="mt-4 text-2xl font-semibold tracking-tight text-balance sm:text-3xl">
              What would you like to know?
            </h1>
            <p className="mt-2 max-w-md text-sm text-balance text-muted-foreground">
              Ask in plain language. Bella answers by running code on your data and shows you the
              code behind every number.
            </p>
          </motion.div>

          <div className="mt-8 w-full">
            <Composer
              onSend={start}
              busy={create.isPending}
              mentionOptions={scope}
              onDatasetReady={(dataset) => {
                setSelected((list) => (list.includes(dataset.id) ? list : [...list, dataset.id]));
                toast.success(`${dataset.name} is ready`, { description: "It is selected for this chat." });
              }}
              placeholder={ready.length ? "Ask about your data, or type @ to mention a dataset…" : "Drop a file here to get started, or ask a question…"}
              autoFocus
            />
          </div>

          <section className="mt-6 w-full space-y-2" aria-labelledby="pick-datasets">
            <div className="flex items-center justify-between gap-2">
              <h2 id="pick-datasets" className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <DatabaseIcon className="size-3.5" aria-hidden="true" />
                {selected.length === 0
                  ? "Using all ready datasets"
                  : `Using ${selected.length} selected dataset${selected.length === 1 ? "" : "s"}`}
              </h2>
              {selected.length > 0 && (
                <Button type="button" variant="link" size="xs" onClick={() => setSelected([])}>
                  Use all
                </Button>
              )}
            </div>
            {datasets.isPending ? (
              <div className="flex gap-2">
                <Skeleton className="h-7 w-28 rounded-full" />
                <Skeleton className="h-7 w-24 rounded-full" />
                <Skeleton className="h-7 w-32 rounded-full" />
              </div>
            ) : ready.length === 0 ? (
              <p className="rounded-xl border border-dashed px-4 py-3 text-sm text-muted-foreground">
                No datasets yet. Drop a CSV, Excel, JSON or Parquet file on the box above, or{" "}
                <Link to="/datasets" className="font-medium text-brand underline-offset-2 hover:underline">
                  manage datasets
                </Link>
                .
              </p>
            ) : (
              <ul className="m-0 flex max-h-32 list-none flex-wrap gap-1.5 overflow-y-auto p-0" aria-label="Datasets">
                {ready.map((d) => {
                  const on = selected.includes(d.id);
                  return (
                    <li key={d.id}>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        aria-pressed={on}
                        onClick={() => toggle(d.id)}
                        className={cn(
                          "rounded-full font-normal",
                          on && "border-brand/50 bg-brand/10 text-brand hover:bg-brand/15 hover:text-brand",
                        )}
                        title={d.row_count !== null ? `${d.row_count.toLocaleString("en-US")} rows` : undefined}
                      >
                        {on ? <CheckIcon aria-hidden="true" /> : <DatabaseIcon aria-hidden="true" />}
                        {d.name}
                      </Button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>

          <section className="mt-6 w-full space-y-2" aria-labelledby="starter-questions">
            <h2 id="starter-questions" className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <SparklesIcon className="size-3.5" aria-hidden="true" /> Try asking
            </h2>
            {profilesLoading && profileIds.length > 0 ? (
              <div className="flex gap-2">
                <Skeleton className="h-7 w-56 rounded-full" />
                <Skeleton className="h-7 w-44 rounded-full" />
              </div>
            ) : (
              <Suggestions className="pb-1">
                {suggestions.map((s) => (
                  <Suggestion key={s} suggestion={s} onClick={start} disabled={create.isPending} className="font-normal" />
                ))}
              </Suggestions>
            )}
          </section>
        </div>
      </ScrollArea>
    </div>
  );
}
