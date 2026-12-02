import { type FormEvent, type ReactNode, useState } from "react";

import { ErrorNotice } from "../../components/ErrorNotice";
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

export type BudgetParse = { ok: true; budget: number | null } | { ok: false; error: string };

/** Parse the budget field: blank means no budget; otherwise a whole number of tokens >= 0. */
export function parseBudget(text: string): BudgetParse {
  const cleaned = text.replace(/[\s,_]/g, "");
  if (cleaned === "") return { ok: true, budget: null };
  if (!/^\d+$/.test(cleaned)) return { ok: false, error: "Enter a whole number of tokens, or leave it blank." };
  const budget = Number(cleaned);
  if (!Number.isSafeInteger(budget)) return { ok: false, error: "That number is too large." };
  return { ok: true, budget };
}

interface BudgetDialogProps {
  trigger: ReactNode;
  workspaceName: string;
  current: number | null;
  /** Saves the new budget (null removes it); the dialog closes when it resolves. */
  onSave: (budget: number | null) => Promise<unknown>;
}

export function BudgetDialog({ trigger, workspaceName, current, onSave }: BudgetDialogProps) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const parsed = parseBudget(text);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!parsed.ok) return;
    setPending(true);
    setError(null);
    try {
      await onSave(parsed.budget);
      setOpen(false);
    } catch (e) {
      setError(e);
    } finally {
      setPending(false);
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (pending) return;
        setOpen(next);
        if (next) {
          setText(current?.toString() ?? "");
          setError(null);
        }
      }}
    >
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="grid gap-4" noValidate>
          <DialogHeader>
            <DialogTitle>Monthly token budget</DialogTitle>
            <DialogDescription>
              Questions in {workspaceName} stop once this many tokens are used in a calendar month
              (UTC). Leave it blank for no limit.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor="budget-input">Tokens per month</Label>
            <Input
              id="budget-input"
              inputMode="numeric"
              placeholder="No budget"
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-invalid={!parsed.ok}
              aria-describedby="budget-help"
              autoFocus
            />
            <p id="budget-help" className={parsed.ok ? "text-xs text-muted-foreground" : "text-xs text-destructive"}>
              {parsed.ok
                ? parsed.budget === null
                  ? "No monthly limit."
                  : `${parsed.budget.toLocaleString()} tokens a month.`
                : parsed.error}
            </p>
          </div>
          <ErrorNotice error={error} />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => setOpen(false)} disabled={pending}>
              Cancel
            </Button>
            <Button type="submit" disabled={!parsed.ok || pending}>
              {pending && <Spinner />}
              {parsed.ok && parsed.budget === null ? "Remove budget" : "Set budget"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
