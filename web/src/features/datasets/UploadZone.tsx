import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2Icon, CircleAlertIcon, CloudUploadIcon, XIcon } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { type DragEvent, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { cn } from "@/lib/utils";
import { describeError } from "../../components/ErrorNotice";
import { ACCEPTED_EXTENSIONS, formatBytes, uploadProblem } from "./format";
import { uploadDataset } from "./upload";

interface UploadItem {
  key: string;
  name: string;
  size: number;
  progress: number;
  state: "uploading" | "done" | "error";
  error?: string;
  controller: AbortController;
}

let nextKey = 0;

/** Drag-and-drop (or click to browse) upload area with per-file progress. */
export function UploadZone({ workspaceId }: { workspaceId: string }) {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);
  const [items, setItems] = useState<UploadItem[]>([]);
  const timers = useRef<number[]>([]);

  useEffect(() => () => timers.current.forEach((t) => window.clearTimeout(t)), []);

  const update = (key: string, patch: Partial<UploadItem>) =>
    setItems((list) => list.map((item) => (item.key === key ? { ...item, ...patch } : item)));
  const dismiss = (key: string) => setItems((list) => list.filter((item) => item.key !== key));

  async function start(file: File) {
    const problem = uploadProblem(file);
    if (problem) {
      toast.error("Can't upload that file", { description: problem });
      return;
    }
    const key = `upload-${(nextKey += 1)}`;
    const controller = new AbortController();
    setItems((list) => [
      ...list,
      { key, name: file.name, size: file.size, progress: 0, state: "uploading", controller },
    ]);
    try {
      await uploadDataset(file, {
        workspaceId,
        signal: controller.signal,
        onProgress: (fraction) => update(key, { progress: Math.round(fraction * 100) }),
      });
      update(key, { state: "done", progress: 100 });
      toast.success(`Uploaded ${file.name}`, { description: "Bella is profiling it now." });
      void queryClient.invalidateQueries({ queryKey: ["datasets"] });
      void queryClient.invalidateQueries({ queryKey: ["palette"] });
      timers.current.push(window.setTimeout(() => dismiss(key), 4000));
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        dismiss(key);
        return;
      }
      const { message } = describeError(error);
      update(key, { state: "error", error: message });
    }
  }

  function startAll(files: FileList | null) {
    if (!files) return;
    for (const file of Array.from(files)) void start(file);
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragging(false);
    startAll(event.dataTransfer.files);
  }

  return (
    <div className="space-y-2">
      <div
        onDragEnter={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragOver={(e) => e.preventDefault()}
        onDragLeave={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
        }}
        onDrop={onDrop}
        className={cn(
          "relative flex flex-col items-center gap-3 rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors sm:flex-row sm:text-left",
          dragging ? "border-primary bg-primary/5" : "border-border bg-card/60 hover:border-primary/40",
        )}
      >
        <span
          className={cn(
            "flex size-11 shrink-0 items-center justify-center rounded-xl transition-colors",
            dragging ? "bg-primary text-primary-foreground" : "bg-brand/10 text-brand",
          )}
          aria-hidden="true"
        >
          <CloudUploadIcon className="size-5" />
        </span>
        <div className="min-w-0 flex-1 space-y-0.5">
          <p className="text-sm font-medium">{dragging ? "Drop to upload" : "Drag files here to upload"}</p>
          <p className="text-xs text-muted-foreground">
            CSV, Excel (.xlsx), JSON or Parquet, up to 1 GB. Each Excel sheet becomes its own dataset.
          </p>
        </div>
        <Button variant="outline" onClick={() => input.current?.click()}>
          Browse files
        </Button>
        <input
          ref={input}
          type="file"
          multiple
          accept={ACCEPTED_EXTENSIONS.join(",")}
          className="sr-only"
          tabIndex={-1}
          aria-label="Choose files to upload"
          onChange={(e) => {
            startAll(e.target.files);
            e.target.value = "";
          }}
        />
      </div>

      <ul className="space-y-2" aria-live="polite">
        <AnimatePresence initial={false}>
          {items.map((item) => (
            <motion.li
              key={item.key}
              layout
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, height: 0 }}
              className="flex items-center gap-3 rounded-lg border bg-card px-3 py-2.5 text-sm"
            >
              {item.state === "done" ? (
                <CheckCircle2Icon className="size-4 shrink-0 text-chart-4" aria-hidden="true" />
              ) : item.state === "error" ? (
                <CircleAlertIcon className="size-4 shrink-0 text-destructive" aria-hidden="true" />
              ) : (
                <CloudUploadIcon className="size-4 shrink-0 text-primary" aria-hidden="true" />
              )}
              <div className="min-w-0 flex-1 space-y-1.5">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="truncate font-medium">{item.name}</span>
                  <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
                    {item.state === "uploading"
                      ? `${item.progress}% of ${formatBytes(item.size)}`
                      : item.state === "done"
                        ? "Uploaded"
                        : "Failed"}
                  </span>
                </div>
                {item.state === "error" ? (
                  <p className="text-xs text-destructive">{item.error}</p>
                ) : (
                  <Progress
                    value={item.progress}
                    aria-label={`Uploading ${item.name}`}
                    className={cn(item.state === "done" && "*:data-[slot=progress-indicator]:bg-chart-4")}
                  />
                )}
              </div>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={item.state === "uploading" ? `Cancel upload of ${item.name}` : `Dismiss ${item.name}`}
                onClick={() => (item.state === "uploading" ? item.controller.abort() : dismiss(item.key))}
              >
                <XIcon />
              </Button>
            </motion.li>
          ))}
        </AnimatePresence>
      </ul>
    </div>
  );
}
