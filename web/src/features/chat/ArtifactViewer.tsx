import { DownloadIcon, ExpandIcon, FileIcon, ImageIcon } from "lucide-react";
import { lazy, Suspense, useCallback, useRef, useState } from "react";
import { toast } from "sonner";
import type { View } from "vega";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import {
  chartFilename,
  triggerDownload,
  useArtifact,
  useObjectUrl,
  type LoadedArtifact,
} from "./artifacts";
import { chartTables, toCsv, type ChartTable } from "./chart-data";

const VegaChart = lazy(() => import("./VegaChart"));

function ChartSkeleton({ className }: { className?: string }) {
  return (
    <Skeleton
      className={cn("aspect-[16/10] w-full rounded-lg", className)}
      aria-label="Loading chart"
      role="status"
    />
  );
}

interface ToolbarButtonProps {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}

function ToolbarButton({ label, onClick, children }: ToolbarButtonProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button type="button" variant="ghost" size="icon-sm" onClick={onClick} aria-label={label}>
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

export interface ArtifactViewerProps {
  artifactId: string;
  /** "inline" in a message (compact, click opens the panel); "panel" fills the side panel. */
  mode?: "inline" | "panel" | "dialog";
  onOpen?: () => void;
  className?: string;
}

/** A chart from an answer: PNG image or interactive Vega-Lite, chosen by Content-Type. */
export function ArtifactViewer({ artifactId, mode = "inline", onOpen, className }: ArtifactViewerProps) {
  const artifact = useArtifact(artifactId);
  const [enlarged, setEnlarged] = useState(false);
  const viewRef = useRef<View | null>(null);
  const onView = useCallback((view: View | null) => {
    viewRef.current = view;
  }, []);

  if (artifact.isPending) return <ChartSkeleton className={className} />;
  if (artifact.isError) {
    return (
      <div
        className={cn(
          "flex aspect-[16/10] w-full flex-col items-center justify-center gap-2 rounded-lg border border-dashed text-sm text-muted-foreground",
          className,
        )}
      >
        <ImageIcon className="size-5" aria-hidden="true" />
        Chart unavailable.
      </div>
    );
  }
  const data = artifact.data;
  // Inline, a click enlarges the chart; the results panel would only show it a second time.
  const open = onOpen ?? (mode === "inline" ? () => setEnlarged(true) : undefined);
  const openLabel = onOpen ? "Show this chart" : "Enlarge chart";

  async function downloadVega(format: "png" | "svg") {
    const view = viewRef.current;
    if (!view) return;
    try {
      const url = await view.toImageURL(format, format === "png" ? 2 : 1);
      triggerDownload(url, chartFilename(artifactId, format));
    } catch {
      toast.error(`Could not export the chart as ${format.toUpperCase()}.`);
    }
  }

  function downloadData(table: ChartTable, index: number, count: number) {
    const url = URL.createObjectURL(new Blob([toCsv(table.rows)], { type: "text/csv;charset=utf-8" }));
    triggerDownload(url, chartFilename(artifactId, count > 1 ? `data-${index + 1}.csv` : "data.csv"));
    window.setTimeout(() => URL.revokeObjectURL(url), 1_000);
  }
  const tables = data.kind === "vegalite" ? chartTables(data.spec) : [];

  const toolbar = (
    <div
      className={cn(
        "flex items-center gap-0.5 rounded-lg bg-background/90 p-0.5 shadow-xs ring-1 ring-border backdrop-blur",
        mode === "inline" &&
          "absolute top-2 right-2 opacity-0 transition-opacity group-hover/chart:opacity-100 group-focus-within/chart:opacity-100 max-md:opacity-100",
      )}
    >
      {mode !== "dialog" && (
        <ToolbarButton label="Enlarge" onClick={() => setEnlarged(true)}>
          <ExpandIcon />
        </ToolbarButton>
      )}
      {data.kind === "vegalite" ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="ghost" size="icon-sm" aria-label="Download chart">
              <DownloadIcon />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => void downloadVega("png")}>Download PNG</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => void downloadVega("svg")}>Download SVG</DropdownMenuItem>
            {tables.map((table, index) => (
              <DropdownMenuItem key={table.name} onSelect={() => downloadData(table, index, tables.length)}>
                {tables.length > 1 ? `Download data ${index + 1} (CSV)` : "Download data (CSV)"}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : (
        <BlobDownloadButton artifactId={artifactId} data={data} />
      )}
    </div>
  );

  return (
    <figure className={cn("group/chart relative m-0 w-full", className)}>
      {mode !== "inline" && <div className="mb-2 flex justify-end">{toolbar}</div>}
      <ArtifactBody data={data} artifactId={artifactId} onView={onView} mode={mode} onOpen={open} openLabel={openLabel} />
      {mode === "inline" && toolbar}
      <Dialog open={enlarged} onOpenChange={setEnlarged}>
        <DialogContent className="sm:max-w-5xl">
          <DialogHeader>
            <DialogTitle>Chart</DialogTitle>
            <DialogDescription className="sr-only">An enlarged view of the chart.</DialogDescription>
          </DialogHeader>
          {enlarged && <ArtifactViewer artifactId={artifactId} mode="dialog" />}
        </DialogContent>
      </Dialog>
    </figure>
  );
}

function BlobDownloadButton({
  artifactId,
  data,
}: {
  artifactId: string;
  data: Extract<LoadedArtifact, { blob: Blob }>;
}) {
  const url = useObjectUrl(data.blob);
  const extension = data.kind === "image" ? (data.contentType.split("/")[1]?.split(";")[0] ?? "png") : "bin";
  return (
    <ToolbarButton
      label={data.kind === "image" ? "Download image" : "Download file"}
      onClick={() => url && triggerDownload(url, chartFilename(artifactId, extension))}
    >
      <DownloadIcon />
    </ToolbarButton>
  );
}

function ArtifactBody({
  data,
  artifactId,
  onView,
  mode,
  onOpen,
  openLabel,
}: {
  data: LoadedArtifact;
  artifactId: string;
  onView: (view: View | null) => void;
  mode: NonNullable<ArtifactViewerProps["mode"]>;
  onOpen?: () => void;
  openLabel: string;
}) {
  const imageUrl = useObjectUrl(data.kind === "image" ? data.blob : null);
  const frame = cn(
    "w-full overflow-hidden rounded-xl border bg-card p-3",
    mode === "inline" && onOpen && "cursor-zoom-in transition-shadow hover:shadow-md",
  );

  let body: React.ReactNode;
  if (data.kind === "vegalite") {
    body = (
      <Suspense fallback={<ChartSkeleton />}>
        <VegaChart spec={data.spec} onView={onView} label="Chart produced by the analysis" />
      </Suspense>
    );
  } else if (data.kind === "image") {
    body = imageUrl ? (
      <img
        src={imageUrl}
        alt="Chart produced by the analysis"
        className={cn("mx-auto block h-auto max-w-full", mode === "dialog" && "max-h-[75vh]")}
      />
    ) : (
      <ChartSkeleton />
    );
  } else {
    body = (
      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        <FileIcon className="size-4" aria-hidden="true" />
        File {chartFilename(artifactId, "").slice(0, -1)} ({data.contentType})
      </p>
    );
  }

  if (mode === "inline" && onOpen) {
    // The chart itself stays interactive (tooltips); a keyboard-reachable button does the same.
    return (
      <div className={frame} onClick={onOpen}>
        {body}
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
          className="sr-only focus:not-sr-only focus:mt-2 focus:inline-block focus:rounded-md focus:px-2 focus:py-1 focus:text-sm focus:ring-2 focus:ring-ring"
        >
          {openLabel}
        </button>
      </div>
    );
  }
  return <div className={frame}>{body}</div>;
}
