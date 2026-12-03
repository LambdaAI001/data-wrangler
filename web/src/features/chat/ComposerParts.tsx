/** Presentational pieces of the composer: upload and mention chips, @ menu, drop overlay. */
import {
  AtSignIcon,
  CheckCircle2Icon,
  DatabaseIcon,
  FileUpIcon,
  LoaderCircleIcon,
  XCircleIcon,
  XIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

import type { Upload } from "./uploads";
import type { MentionOption } from "./useMentionMenu";

const dismissClass =
  "rounded-sm p-0.5 hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none";

function uploadStatus(upload: Upload, note?: string): string {
  if (upload.state === "uploading") return "Uploading…";
  if (upload.state === "processing") return "Processing…";
  if (upload.state === "ready") return note ?? "Ready";
  return upload.error ?? "Failed";
}

export function UploadChip({ upload, note, onDismiss }: { upload: Upload; note?: string; onDismiss: () => void }) {
  const icon =
    upload.state === "ready" ? (
      <CheckCircle2Icon className="text-emerald-600 dark:text-emerald-400" />
    ) : upload.state === "failed" ? (
      <XCircleIcon className="text-destructive" />
    ) : (
      <LoaderCircleIcon className="motion-safe:animate-spin" />
    );
  return (
    <Badge
      variant="secondary"
      className="h-auto max-w-full gap-1.5 rounded-lg py-1 pr-1 text-xs font-normal whitespace-normal"
    >
      {icon}
      <span className="font-medium">{upload.filename}</span>
      <span className="text-muted-foreground">{uploadStatus(upload, note)}</span>
      {upload.state !== "uploading" && upload.state !== "processing" && (
        <button type="button" onClick={onDismiss} className={dismissClass} aria-label={`Dismiss ${upload.filename}`}>
          <XIcon className="size-3" />
        </button>
      )}
    </Badge>
  );
}

export function MentionChip({ option, onRemove }: { option: MentionOption; onRemove: () => void }) {
  return (
    <Badge variant="outline" className="gap-1 rounded-md pr-0.5 font-normal">
      <AtSignIcon aria-hidden="true" />
      {option.name}
      <button type="button" className={dismissClass} aria-label={`Remove ${option.name}`} onClick={onRemove}>
        <XIcon className="size-3" />
      </button>
    </Badge>
  );
}

export function MentionMenu({
  listId,
  options,
  active,
  onHover,
  onChoose,
}: {
  listId: string;
  options: readonly MentionOption[];
  active: number;
  onHover: (index: number) => void;
  onChoose: (option: MentionOption) => void;
}) {
  return (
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
            onMouseEnter={() => onHover(index)}
            onMouseDown={(event) => {
              event.preventDefault(); // keep focus in the textarea
              onChoose(option);
            }}
          >
            <DatabaseIcon className="size-4 text-muted-foreground" aria-hidden="true" />
            <span className="truncate">{option.name}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function DropOverlay() {
  return (
    <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center gap-2 rounded-xl border-2 border-dashed border-brand bg-background/90 text-sm font-medium text-brand">
      <FileUpIcon className="size-4" aria-hidden="true" /> Drop to add it as a dataset
    </div>
  );
}
