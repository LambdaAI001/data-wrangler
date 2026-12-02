import {
  ArrowUpIcon,
  AtSignIcon,
  CheckCircle2Icon,
  DatabaseIcon,
  FileUpIcon,
  LoaderCircleIcon,
  PaperclipIcon,
  SquareIcon,
  XCircleIcon,
  XIcon,
} from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ClipboardEvent,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import { toast } from "sonner";

import type { Dataset } from "@/api/types";
import {
  PromptInput,
  PromptInputBody,
  PromptInputButton,
  PromptInputFooter,
  PromptInputHeader,
  PromptInputSubmit,
  PromptInputTextarea,
  PromptInputTools,
} from "@/components/ai-elements/prompt-input";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import {
  buildQuestion,
  filterMentionOptions,
  findMentionQuery,
  removeMentionQuery,
  type MentionQuery,
} from "./mentions";
import { ACCEPT_ATTRIBUTE, isAcceptedFile, useDatasetUploads, type Upload } from "./uploads";

export interface MentionOption {
  id: string;
  name: string;
}

export interface ComposerProps {
  /** Send a question. The composer clears itself; it is not called while ``busy``. */
  onSend: (question: string) => void;
  busy: boolean;
  onStop?: () => void;
  /** Datasets the @ menu offers. */
  mentionOptions: readonly MentionOption[];
  /** Called once for each uploaded dataset that finishes processing. */
  onDatasetReady?: (dataset: Dataset) => void;
  /** Add a newly ready upload as an @ hint (when the conversation may use any dataset). */
  mentionUploads?: boolean;
  /** Shown on a ready upload the conversation cannot use. */
  uploadNote?: string;
  /** Put this text back in the composer (for example after a failed send). */
  restore?: { text: string; nonce: number } | null;
  placeholder?: string;
  autoFocus?: boolean;
  className?: string;
}

function UploadChip({ upload, note, onDismiss }: { upload: Upload; note?: string; onDismiss: () => void }) {
  const icon =
    upload.state === "ready" ? (
      <CheckCircle2Icon className="text-emerald-600 dark:text-emerald-400" />
    ) : upload.state === "failed" ? (
      <XCircleIcon className="text-destructive" />
    ) : (
      <LoaderCircleIcon className="motion-safe:animate-spin" />
    );
  const status =
    upload.state === "uploading"
      ? "Uploading…"
      : upload.state === "processing"
        ? "Processing…"
        : upload.state === "ready"
          ? (note ?? "Ready")
          : (upload.error ?? "Failed");
  return (
    <Badge
      variant="secondary"
      className="h-auto max-w-full gap-1.5 rounded-lg py-1 pr-1 text-xs font-normal whitespace-normal"
    >
      {icon}
      <span className="font-medium">{upload.filename}</span>
      <span className="text-muted-foreground">{status}</span>
      {upload.state !== "uploading" && upload.state !== "processing" && (
        <button
          type="button"
          onClick={onDismiss}
          className="rounded-sm p-0.5 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
          aria-label={`Dismiss ${upload.filename}`}
        >
          <XIcon className="size-3" />
        </button>
      )}
    </Badge>
  );
}

/** The question box: @ dataset hints, file drop/paste to upload, Enter to send, stop. */
export function Composer({
  onSend,
  busy,
  onStop,
  mentionOptions,
  onDatasetReady,
  mentionUploads = false,
  uploadNote,
  restore,
  placeholder = "Ask Bella about your data…",
  autoFocus = false,
  className,
}: ComposerProps) {
  const [text, setText] = useState("");
  const [mentions, setMentions] = useState<MentionOption[]>([]);
  const [mention, setMention] = useState<MentionQuery | null>(null);
  const [active, setActive] = useState(0);
  const [dragging, setDragging] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const listId = useId();

  const addMention = useCallback((option: MentionOption) => {
    setMentions((list) => (list.some((m) => m.id === option.id) ? list : [...list, option]));
  }, []);

  const { uploads, upload, dismiss } = useDatasetUploads((dataset) => {
    if (mentionUploads) addMention({ id: dataset.id, name: dataset.name });
    onDatasetReady?.(dataset);
  });

  useEffect(() => {
    if (!restore) return;
    setText(restore.text);
    textareaRef.current?.focus();
  }, [restore]);

  const options = mention ? filterMentionOptions(mentionOptions, mention.query) : [];
  const menuOpen = mention !== null && options.length > 0;

  function syncMention(value: string, caret: number) {
    const next = findMentionQuery(value, caret);
    setMention(next);
    setActive(0);
  }

  function choose(option: MentionOption) {
    if (!mention) return;
    const next = removeMentionQuery(text, mention);
    setText(next.text);
    setMention(null);
    addMention(option);
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(next.caret, next.caret);
    });
  }

  function send() {
    if (busy) return;
    const question = buildQuestion(text, mentions.map((m) => m.name));
    if (!question) return;
    onSend(question);
    setText("");
    setMentions([]);
    setMention(null);
  }

  function handleFiles(files: FileList | File[]) {
    for (const file of Array.from(files)) {
      if (!isAcceptedFile(file.name)) {
        toast.error(`${file.name} is not a supported file`, {
          description: "Upload a CSV, Excel (.xlsx), JSON or Parquet file.",
        });
        continue;
      }
      void upload(file);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (menuOpen) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        const step = event.key === "ArrowDown" ? 1 : -1;
        setActive((i) => (i + step + options.length) % options.length);
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") {
        event.preventDefault();
        const option = options[active];
        if (option) choose(option);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setMention(null);
        return;
      }
    }
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      // Handled here rather than by the form, so a turn in progress never clears the draft.
      event.preventDefault();
      send();
    }
  }

  function onPaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const files = Array.from(event.clipboardData?.files ?? []);
    if (files.length > 0) {
      event.preventDefault();
      handleFiles(files);
    }
  }

  const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes("Files");

  function openMentionMenu() {
    const el = textareaRef.current;
    if (!el) return;
    const caret = el.selectionStart ?? text.length;
    const needsSpace = caret > 0 && !/\s$/.test(text.slice(0, caret));
    const insert = `${needsSpace ? " " : ""}@`;
    const value = text.slice(0, caret) + insert + text.slice(caret);
    setText(value);
    syncMention(value, caret + insert.length);
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(caret + insert.length, caret + insert.length);
    });
  }

  const activeId = menuOpen ? `${listId}-${active}` : undefined;

  return (
    <div
      className={cn("relative", className)}
      // Capture-phase handlers take file drops before the prompt input's own attachment
      // handling (files become datasets here, not message attachments).
      onDragOverCapture={(event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        event.stopPropagation();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false);
      }}
      onDropCapture={(event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        event.stopPropagation();
        setDragging(false);
        handleFiles(event.dataTransfer.files);
      }}
    >
      {menuOpen && (
        <div className="absolute right-0 bottom-full left-0 z-20 mb-2 overflow-hidden rounded-xl border bg-popover p-1 text-popover-foreground shadow-lg">
          <p className="px-2 py-1 text-xs text-muted-foreground">Mention a dataset</p>
          <ul id={listId} role="listbox" aria-label="Datasets" className="m-0 max-h-60 list-none overflow-auto p-0">
            {options.map((option, index) => (
              <li
                key={option.id}
                id={`${listId}-${index}`}
                role="option"
                aria-selected={index === active}
                className={cn(
                  "flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm",
                  index === active && "bg-accent text-accent-foreground",
                )}
                onMouseEnter={() => setActive(index)}
                onMouseDown={(event) => {
                  event.preventDefault(); // keep focus in the textarea
                  choose(option);
                }}
              >
                <DatabaseIcon className="size-4 text-muted-foreground" aria-hidden="true" />
                <span className="truncate">{option.name}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {dragging && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center gap-2 rounded-xl border-2 border-dashed border-brand bg-background/90 text-sm font-medium text-brand">
          <FileUpIcon className="size-4" aria-hidden="true" /> Drop to add it as a dataset
        </div>
      )}
      <input
        ref={fileInputRef}
        type="file"
        accept={ACCEPT_ATTRIBUTE}
        multiple
        className="hidden"
        aria-hidden="true"
        tabIndex={-1}
        onChange={(event) => {
          if (event.currentTarget.files) handleFiles(event.currentTarget.files);
          event.currentTarget.value = "";
        }}
      />
      <PromptInput
        onSubmit={() => send()}
        className="rounded-2xl bg-background shadow-sm [&_[data-slot=input-group]]:rounded-2xl [&_[data-slot=input-group]]:border-border/80 [&_[data-slot=input-group]]:shadow-[0_1px_2px_rgb(0_0_0/0.04),0_4px_16px_-4px_rgb(0_0_0/0.08)]"
      >
        {(mentions.length > 0 || uploads.length > 0) && (
          <PromptInputHeader className="px-3 pt-2.5">
            {mentions.map((m) => (
              <Badge key={m.id} variant="outline" className="gap-1 rounded-md pr-0.5 font-normal">
                <AtSignIcon aria-hidden="true" />
                {m.name}
                <button
                  type="button"
                  className="rounded-sm p-0.5 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
                  aria-label={`Remove ${m.name}`}
                  onClick={() => setMentions((list) => list.filter((x) => x.id !== m.id))}
                >
                  <XIcon className="size-3" />
                </button>
              </Badge>
            ))}
            {uploads.map((u) => (
              <UploadChip
                key={u.key}
                upload={u}
                note={u.state === "ready" ? uploadNote : undefined}
                onDismiss={() => dismiss(u.key)}
              />
            ))}
          </PromptInputHeader>
        )}
        <PromptInputBody>
          <PromptInputTextarea
            ref={textareaRef}
            value={text}
            placeholder={placeholder}
            autoFocus={autoFocus}
            aria-label="Message Bella"
            aria-autocomplete="list"
            aria-expanded={menuOpen}
            aria-controls={menuOpen ? listId : undefined}
            aria-activedescendant={activeId}
            onChange={(event) => {
              setText(event.currentTarget.value);
              syncMention(event.currentTarget.value, event.currentTarget.selectionStart ?? 0);
            }}
            onSelect={(event) => {
              const el = event.currentTarget;
              if (mention) syncMention(el.value, el.selectionStart ?? 0);
            }}
            onBlur={() => setMention(null)}
            onKeyDown={onKeyDown}
            onPaste={onPaste}
            className="min-h-14 px-4 pt-3 text-[0.95rem]"
          />
        </PromptInputBody>
        <PromptInputFooter className="px-2 pb-2">
          <PromptInputTools>
            <PromptInputButton
              tooltip="Upload a dataset (CSV, Excel, JSON, Parquet)"
              onClick={() => fileInputRef.current?.click()}
              aria-label="Upload a dataset"
            >
              <PaperclipIcon className="size-4" />
            </PromptInputButton>
            <PromptInputButton
              tooltip={{ content: "Mention a dataset", shortcut: "@" }}
              onClick={openMentionMenu}
              aria-label="Mention a dataset"
              disabled={mentionOptions.length === 0}
            >
              <AtSignIcon className="size-4" />
            </PromptInputButton>
            <span className="hidden pl-1 text-xs text-muted-foreground sm:inline">
              Enter to send, Shift+Enter for a new line
            </span>
          </PromptInputTools>
          <PromptInputSubmit
            status={busy ? "streaming" : undefined}
            onStop={onStop}
            disabled={!busy && !text.trim()}
            aria-label={busy ? "Stop watching this answer" : "Send"}
            onClick={(event) => {
              event.preventDefault();
              send();
            }}
            className="size-8 rounded-full"
          >
            {busy ? <SquareIcon className="size-3.5 fill-current" /> : <ArrowUpIcon className="size-4" />}
          </PromptInputSubmit>
        </PromptInputFooter>
      </PromptInput>
    </div>
  );
}
