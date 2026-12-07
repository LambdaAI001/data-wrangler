/** The question box: @ dataset hints, file drop/paste to upload, Enter to send, stop. */
import { ArrowUpIcon, AtSignIcon, PaperclipIcon, SquareIcon } from "lucide-react";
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
import { cn } from "@/lib/utils";

import { DropOverlay, MentionChip, MentionMenu, ModeToggle, UploadChip } from "./ComposerParts";
import { buildQuestion } from "./mentions";
import { ACCEPT_ATTRIBUTE, isAcceptedFile, useDatasetUploads } from "./uploads";
import { useMentionMenu, type MentionOption } from "./useMentionMenu";

export type { MentionOption } from "./useMentionMenu";

export interface ComposerProps {
  /** Send a question. The composer clears itself; it is not called while ``busy``. */
  onSend: (question: string) => void;
  busy: boolean;
  onStop?: () => void;
  /** Stop was pressed and the server has not confirmed yet. */
  stopping?: boolean;
  /** Datasets the @ menu offers. */
  mentionOptions: readonly MentionOption[];
  /** The dataset chips, when the page owns them (the welcome screen's dataset scope). */
  mentions?: readonly MentionOption[];
  onMentionsChange?: (mentions: MentionOption[]) => void;
  /** Prefix the question with the chips ("Using @a: …"). Off when the chips set the scope. */
  mentionsAsHint?: boolean;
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

const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes("Files");

export function Composer({
  onSend,
  busy,
  onStop,
  stopping = false,
  mentionOptions,
  mentions: controlledMentions,
  onMentionsChange,
  mentionsAsHint = true,
  onDatasetReady,
  mentionUploads = false,
  uploadNote,
  restore,
  placeholder = "Ask Bella about your data…",
  autoFocus = false,
  className,
}: ComposerProps) {
  const [text, setText] = useState("");
  const [ownMentions, setOwnMentions] = useState<MentionOption[]>([]);
  const mentions = controlledMentions ?? ownMentions;
  const mentionsRef = useRef(mentions);
  mentionsRef.current = mentions;
  const setMentions = useCallback(
    (update: (list: MentionOption[]) => MentionOption[]) => {
      const next = update([...mentionsRef.current]);
      if (onMentionsChange) onMentionsChange(next);
      else setOwnMentions(next);
    },
    [onMentionsChange],
  );
  const [dragging, setDragging] = useState(false);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const listId = useId();

  const addMention = useCallback(
    (option: MentionOption) => {
      setMentions((list) => (list.some((m) => m.id === option.id) ? list : [...list, option]));
    },
    [setMentions],
  );
  const menu = useMentionMenu({ text, setText, options: mentionOptions, textareaRef, onChoose: addMention });
  const { uploads, upload, dismiss } = useDatasetUploads((dataset) => {
    if (mentionUploads) addMention({ id: dataset.id, name: dataset.name });
    onDatasetReady?.(dataset);
  });

  useEffect(() => {
    if (!restore) return;
    setText(restore.text);
    textareaRef.current?.focus();
  }, [restore]);

  function send() {
    if (busy) return;
    const question = mentionsAsHint ? buildQuestion(text, mentions.map((m) => m.name)) : text.trim();
    if (!question) return;
    onSend(question);
    setText("");
    if (mentionsAsHint) setMentions(() => []);
    menu.close();
  }

  function handleFiles(files: FileList | File[]) {
    for (const file of Array.from(files)) {
      if (isAcceptedFile(file.name)) {
        void upload(file);
      } else {
        toast.error(`${file.name} is not a supported file`, {
          description: "Upload a CSV, Excel (.xlsx), JSON or Parquet file.",
        });
      }
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (menu.handleKey(event)) return;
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
      {menu.open && (
        <MentionMenu
          listId={listId}
          options={menu.matches}
          active={menu.active}
          onHover={menu.setActive}
          onChoose={menu.choose}
        />
      )}
      {dragging && <DropOverlay />}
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
              <MentionChip key={m.id} option={m} onRemove={() => setMentions((list) => list.filter((x) => x.id !== m.id))} />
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
            aria-expanded={menu.open}
            aria-controls={menu.open ? listId : undefined}
            aria-activedescendant={menu.open ? `${listId}-${menu.active}` : undefined}
            onChange={(event) => {
              setText(event.currentTarget.value);
              menu.sync(event.currentTarget.value, event.currentTarget.selectionStart ?? 0);
            }}
            onSelect={(event) => {
              const el = event.currentTarget;
              if (menu.mention) menu.sync(el.value, el.selectionStart ?? 0);
            }}
            onBlur={menu.close}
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
              onClick={menu.openMenu}
              aria-label="Mention a dataset"
              disabled={mentionOptions.length === 0}
            >
              <AtSignIcon className="size-4" />
            </PromptInputButton>
            <ModeToggle />
            <span className="hidden pl-1 text-xs text-muted-foreground lg:inline">
              Enter to send, Shift+Enter for a new line
            </span>
          </PromptInputTools>
          <PromptInputSubmit
            status={busy ? "streaming" : undefined}
            onStop={onStop}
            disabled={(!busy && !text.trim()) || stopping}
            aria-label={stopping ? "Stopping this answer" : busy ? "Stop this answer" : "Send"}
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
