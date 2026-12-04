/** Add or edit one glossary term. */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type FormEvent, type ReactNode, useState } from "react";
import { toast } from "sonner";

import { api } from "@/api/client";
import type { GlossaryTerm } from "@/api/types";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";

import { DEFINITION_MAX, type TermForm, termPayload, validateTerm } from "./glossary";

export function TermDialog({ trigger, term }: { trigger: ReactNode; term: GlossaryTerm | null }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        {open && <TermFormBody term={term} onDone={() => setOpen(false)} />}
      </DialogContent>
    </Dialog>
  );
}

function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: ReactNode }) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {error ? (
        <p id={`${id}-error`} className="text-xs text-destructive">
          {error}
        </p>
      ) : (
        hint && (
          <p id={`${id}-hint`} className="text-xs text-muted-foreground">
            {hint}
          </p>
        )
      )}
    </div>
  );
}

function TermFormBody({ term, onDone }: { term: GlossaryTerm | null; onDone: () => void }) {
  const queryClient = useQueryClient();
  const editing = term !== null;
  const [form, setForm] = useState<TermForm>(() => ({
    term: term?.term ?? "",
    definition: term?.definition ?? "",
    synonyms: term?.synonyms.join(", ") ?? "",
  }));
  const [submitted, setSubmitted] = useState(false);
  const errors = submitted ? validateTerm(form) : {};
  const save = useMutation({
    mutationFn: () =>
      api<GlossaryTerm>(editing ? `/api/v1/glossary/${term.id}` : "/api/v1/glossary", {
        method: editing ? "PATCH" : "POST",
        body: JSON.stringify(termPayload(form)),
      }),
    onSuccess: (saved) => {
      toast.success(editing ? `Saved “${saved.term}”` : `Added “${saved.term}”`, {
        description: editing ? undefined : "Bella will use this definition from your next question.",
      });
      void queryClient.invalidateQueries({ queryKey: ["glossary"] });
      onDone();
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    setSubmitted(true);
    if (Object.keys(validateTerm(form)).length === 0) save.mutate();
  }

  const set = (key: keyof TermForm) => (event: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [key]: event.target.value }));

  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <DialogHeader>
        <DialogTitle>{editing ? "Edit term" : "Add a term"}</DialogTitle>
        <DialogDescription>
          When a question uses this term, Bella applies your definition and says so in its answer.
        </DialogDescription>
      </DialogHeader>
      <Field id="term-name" label="Term" error={errors.term}>
        <Input
          id="term-name"
          value={form.term}
          onChange={set("term")}
          placeholder="Loss ratio"
          autoComplete="off"
          aria-invalid={!!errors.term}
          aria-describedby={errors.term ? "term-name-error" : undefined}
          autoFocus
        />
      </Field>
      <Field
        id="term-definition"
        label="Definition"
        hint="Name the columns or the formula where you can, for example: claims paid ÷ earned premium, same period."
        error={errors.definition}
      >
        <Textarea
          id="term-definition"
          value={form.definition}
          onChange={set("definition")}
          rows={4}
          maxLength={DEFINITION_MAX + 200}
          aria-invalid={!!errors.definition}
          aria-describedby={errors.definition ? "term-definition-error" : "term-definition-hint"}
        />
      </Field>
      <Field id="term-synonyms" label="Other names (optional)" hint="Separate with commas, for example: LR, claims ratio." error={errors.synonyms}>
        <Input
          id="term-synonyms"
          value={form.synonyms}
          onChange={set("synonyms")}
          autoComplete="off"
          aria-invalid={!!errors.synonyms}
          aria-describedby={errors.synonyms ? "term-synonyms-error" : "term-synonyms-hint"}
        />
      </Field>
      <ErrorNotice error={save.error} className="mb-0" />
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" disabled={save.isPending}>
          {save.isPending && <Spinner />}
          {editing ? "Save" : "Add term"}
        </Button>
      </DialogFooter>
    </form>
  );
}
