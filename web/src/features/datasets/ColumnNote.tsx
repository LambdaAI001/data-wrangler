/** A column's description: what it means, as people in the workspace wrote it. */
import { PencilIcon, PlusIcon } from "lucide-react";
import { type FormEvent, useState } from "react";

import { describeError } from "@/components/ErrorNotice";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/spinner";
import { Textarea } from "@/components/ui/textarea";

export const NOTE_MAX = 1000;

interface ColumnNoteProps {
  column: string;
  note: string;
  /** Absent when the viewer can't edit. */
  onSave?: (text: string) => Promise<void>;
}

export function ColumnNote({ column, note, onSave }: ColumnNoteProps) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(note);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!onSave) return;
    setSaving(true);
    setError(null);
    try {
      await onSave(text.trim());
      setEditing(false);
    } catch (err) {
      setError(describeError(err).message);
    } finally {
      setSaving(false);
    }
  }

  if (editing) {
    const id = `note-${column}`;
    return (
      <form onSubmit={submit} className="grid gap-2">
        <label htmlFor={id} className="sr-only">
          Description of {column}
        </label>
        <Textarea
          id={id}
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={3}
          maxLength={NOTE_MAX}
          placeholder="What this column means, its unit or currency, and any codes"
          className="text-xs"
          autoFocus
        />
        {error && <p className="text-xs text-destructive">{error}</p>}
        <div className="flex justify-end gap-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setText(note);
              setError(null);
              setEditing(false);
            }}
          >
            Cancel
          </Button>
          <Button type="submit" size="sm" disabled={saving}>
            {saving && <Spinner />}
            Save
          </Button>
        </div>
      </form>
    );
  }

  if (note) {
    return (
      <div className="group/note flex items-start gap-1.5">
        <p className="min-w-0 flex-1 text-xs text-pretty whitespace-pre-line text-foreground/90">{note}</p>
        {onSave && (
          <Button
            variant="ghost"
            size="icon"
            className="size-6 shrink-0 text-muted-foreground"
            aria-label={`Edit the description of ${column}`}
            onClick={() => {
              setText(note);
              setEditing(true);
            }}
          >
            <PencilIcon className="size-3.5" />
          </Button>
        )}
      </div>
    );
  }

  return onSave ? (
    <Button
      variant="ghost"
      size="sm"
      className="h-7 justify-start px-1.5 text-xs text-muted-foreground"
      onClick={() => {
        setText("");
        setEditing(true);
      }}
      aria-label={`Add a description of ${column}`}
    >
      <PlusIcon className="size-3.5" aria-hidden="true" />
      Add description
    </Button>
  ) : null;
}
