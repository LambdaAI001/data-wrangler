/** The workspace glossary: how this organisation defines its terms. Bella applies them. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpenIcon, PencilIcon, PlusIcon, SearchIcon, Trash2Icon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { api } from "../api/client";
import type { GlossaryTerm } from "../api/types";
import { ErrorNotice } from "../components/ErrorNotice";
import { atLeast, useWorkspace } from "../hooks";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { filterTerms } from "@/features/glossary/glossary";
import { TermDialog } from "@/features/glossary/TermDialog";
import { ConfirmDialog } from "@/features/shell/ConfirmDialog";
import { EmptyState, Page, PageHeader } from "@/features/shell/page";

function TermRow({ term, canEdit, onDelete }: { term: GlossaryTerm; canEdit: boolean; onDelete: () => Promise<void> }) {
  return (
    <li className="flex gap-3 px-4 py-4">
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <h2 className="text-sm font-semibold">{term.term}</h2>
          {term.synonyms.map((s) => (
            <Badge key={s} variant="secondary" className="font-normal">
              {s}
            </Badge>
          ))}
        </div>
        <p className="text-sm text-pretty whitespace-pre-line text-muted-foreground">{term.definition}</p>
      </div>
      {canEdit && (
        <div className="flex shrink-0 items-start gap-1">
          <TermDialog
            term={term}
            trigger={
              <Button variant="ghost" size="icon" aria-label={`Edit ${term.term}`}>
                <PencilIcon />
              </Button>
            }
          />
          <ConfirmDialog
            trigger={
              <Button variant="ghost" size="icon" aria-label={`Delete ${term.term}`}>
                <Trash2Icon />
              </Button>
            }
            title={`Delete “${term.term}”?`}
            description="Bella stops applying this definition from the next question. Past answers don't change."
            confirmLabel="Delete term"
            onConfirm={onDelete}
          />
        </div>
      )}
    </li>
  );
}

export function GlossaryPage() {
  const { workspace, role } = useWorkspace();
  const canEdit = atLeast(role, "member");
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const terms = useQuery({
    queryKey: ["glossary", workspace?.id],
    queryFn: () => api<GlossaryTerm[]>("/api/v1/glossary"),
    enabled: !!workspace,
  });
  const shown = filterTerms(terms.data ?? [], query);

  async function remove(term: GlossaryTerm) {
    await api(`/api/v1/glossary/${term.id}`, { method: "DELETE" });
    toast.success(`Deleted “${term.term}”`);
    void queryClient.invalidateQueries({ queryKey: ["glossary"] });
  }

  const addButton = (
    <TermDialog
      term={null}
      trigger={
        <Button>
          <PlusIcon data-icon="inline-start" />
          Add term
        </Button>
      }
    />
  );

  return (
    <Page className="max-w-4xl">
      <PageHeader
        title="Glossary"
        description="How your organisation defines its terms. When a question uses one, Bella applies your definition and says so in its answer."
        actions={canEdit ? addButton : undefined}
      />
      <ErrorNotice error={terms.error} />
      {terms.isPending ? (
        <div className="space-y-3 rounded-xl border bg-card p-4">
          {[0, 1, 2].map((i) => (
            <div key={i} className="space-y-2">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="h-3.5 w-full max-w-xl" />
            </div>
          ))}
        </div>
      ) : terms.data && terms.data.length === 0 ? (
        <EmptyState
          title="No terms yet"
          description={
            canEdit
              ? "Add the metrics and words your team uses, such as loss ratio or active customer, so Bella calculates them your way."
              : "Your workspace hasn't defined any terms yet. Members can add them."
          }
          action={canEdit ? addButton : undefined}
        />
      ) : terms.data ? (
        <div className="space-y-3">
          <div className="relative max-w-sm">
            <SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
            <Input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search terms"
              aria-label="Search terms"
              className="pl-9"
            />
          </div>
          <div className="overflow-hidden rounded-xl border bg-card">
            <div className="flex items-center gap-2 border-b px-4 py-2.5 text-xs font-medium text-muted-foreground">
              <BookOpenIcon className="size-3.5" aria-hidden="true" />
              {query ? `${shown.length} of ${terms.data.length} terms` : `${terms.data.length} term${terms.data.length === 1 ? "" : "s"}`}
            </div>
            {shown.length === 0 ? (
              <p className="px-4 py-6 text-center text-sm text-muted-foreground">No terms match “{query}”.</p>
            ) : (
              <ul className="divide-y">
                {shown.map((t) => (
                  <TermRow key={t.id} term={t} canEdit={canEdit} onDelete={() => remove(t)} />
                ))}
              </ul>
            )}
          </div>
        </div>
      ) : null}
    </Page>
  );
}
