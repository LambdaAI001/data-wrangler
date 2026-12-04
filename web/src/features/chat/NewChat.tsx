import { useMutation, useQueries, useQueryClient } from "@tanstack/react-query";
import { SparklesIcon } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { DatasetDetail } from "@/api/types";
import { Suggestion } from "@/components/ai-elements/suggestion";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { PrivacyNote } from "@/features/privacy/PrivacyNote";

import { Composer } from "./Composer";
import { useReadyDatasets } from "./ConversationView";
import { BellaHero } from "./Mascot";
import { suggestQuestions, type ProfiledDataset } from "./suggestions";
import { WelcomeDatasets } from "./WelcomeDatasets";

/** How many datasets' profiles feed the starter questions. */
const PROFILE_LIMIT = 3;

/** The welcome screen: Bella, a dataset picker, starter questions and the composer. */
export function NewChat() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const datasets = useReadyDatasets();
  const [params, setParams] = useSearchParams();
  // "Ask about it" links here as /chat?datasets=<id>,<id>: those datasets start selected.
  const [selected, setSelected] = useState<string[]>(() =>
    (params.get("datasets") ?? "").split(",").filter(Boolean),
  );
  useEffect(() => {
    if (params.has("datasets")) setParams({}, { replace: true });
  }, [params, setParams]);
  const ready = datasets.data ?? [];
  // The chips in the composer are the selection: picking a pill adds one, removing one unpicks.
  const chips = selected.flatMap((id) => {
    const d = ready.find((x) => x.id === id);
    return d ? [{ id: d.id, name: d.name }] : [];
  });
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
        // Only datasets that are ready: a stale id from an old link would fail the request.
        body: JSON.stringify({ dataset_ids: datasets.isPending ? selected : chips.map((c) => c.id) }),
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
      <div className="flex h-12 shrink-0 items-center px-3">
        <SidebarTrigger aria-label="Toggle navigation" />
      </div>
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
              mentionOptions={ready}
              mentions={chips}
              onMentionsChange={(list) => setSelected(list.map((m) => m.id))}
              mentionsAsHint={false}
              onDatasetReady={(dataset) => {
                setSelected((list) => (list.includes(dataset.id) ? list : [...list, dataset.id]));
                toast.success(`${dataset.name} is ready`, { description: "It is selected for this chat." });
              }}
              placeholder={
                chips.length === 1
                  ? `Ask about ${chips[0]?.name}…`
                  : chips.length > 1
                    ? `Ask about these ${chips.length} datasets…`
                    : ready.length
                      ? "Ask about your data, or type @ to choose a dataset…"
                      : "Drop a file here to get started, or ask a question…"
              }
              autoFocus
            />
            <div className="mt-1.5 flex justify-center">
              <PrivacyNote />
            </div>
          </div>

          <WelcomeDatasets
            ready={ready}
            loading={datasets.isPending}
            selected={selected}
            onToggle={toggle}
            onUseAll={() => setSelected([])}
          />

          {/* No data yet: WelcomeDatasets says what to do first; there is nothing to suggest. */}
          {(ready.length > 0 || datasets.isPending) && (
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
                // Stacked on phones (a sideways-scrolling row hides the second question), wrapped above.
                <ul className="m-0 flex list-none flex-col items-start gap-1.5 p-0 sm:flex-row sm:flex-wrap">
                  {suggestions.map((s) => (
                    <li key={s} className="max-w-full">
                      <Suggestion
                        suggestion={s}
                        onClick={start}
                        disabled={create.isPending}
                        className="h-auto min-h-8 max-w-full justify-start py-1.5 text-left font-normal whitespace-normal"
                      />
                    </li>
                  ))}
                </ul>
              )}
            </section>
          )}
        </div>
      </ScrollArea>
    </div>
  );
}
