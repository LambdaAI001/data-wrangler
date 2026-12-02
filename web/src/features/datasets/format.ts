import {
  CalendarIcon,
  DatabaseIcon,
  FileIcon,
  FileJsonIcon,
  FileSpreadsheetIcon,
  FileTextIcon,
  HashIcon,
  ShapesIcon,
  TagsIcon,
  TimerIcon,
  ToggleLeftIcon,
  TypeIcon,
  type LucideIcon,
} from "lucide-react";

import type { Dataset, DatasetStatus, ProfileColumn } from "../../api/types";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}

/** "1,234" or an en dash for unknown counts. */
export function formatCount(value: number | null | undefined): string {
  return value === null || value === undefined ? "–" : value.toLocaleString();
}

const RELATIVE = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
const STEPS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["week", 7 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
];

/** "3 hours ago", "yesterday", "just now". */
export function relativeTime(iso: string, now: number = Date.now()): string {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000);
  for (const [unit, size] of STEPS) {
    if (Math.abs(seconds) >= size) return RELATIVE.format(Math.round(seconds / size), unit);
  }
  return "just now";
}

export interface FileKind {
  label: string;
  icon: LucideIcon;
  /** Tailwind classes for the icon tile. */
  tone: string;
}

const KINDS: Record<string, FileKind> = {
  csv: { label: "CSV", icon: FileTextIcon, tone: "bg-chart-4/12 text-chart-4" },
  xlsx: { label: "Excel", icon: FileSpreadsheetIcon, tone: "bg-chart-4/12 text-chart-4" },
  json: { label: "JSON", icon: FileJsonIcon, tone: "bg-chart-3/15 text-chart-3" },
  parquet: { label: "Parquet", icon: ShapesIcon, tone: "bg-chart-2/12 text-chart-2" },
  database: { label: "Database", icon: DatabaseIcon, tone: "bg-brand/10 text-brand" },
  other: { label: "File", icon: FileIcon, tone: "bg-muted text-muted-foreground" },
};

/** The source kind of a dataset: its file type, or "Database" for imports. */
export function fileKind(dataset: Pick<Dataset, "connection_id" | "original_filename">): FileKind {
  if (dataset.connection_id) return KINDS.database!;
  const extension = dataset.original_filename.split(".").pop()?.toLowerCase() ?? "";
  return KINDS[extension] ?? KINDS.other!;
}

export const ACCEPTED_EXTENSIONS = [".csv", ".xlsx", ".json", ".parquet"] as const;
export const MAX_UPLOAD_BYTES = 1024 ** 3;

/** Why a file cannot be uploaded, or null when it can. */
export function uploadProblem(file: Pick<File, "name" | "size">): string | null {
  const name = file.name.toLowerCase();
  if (!ACCEPTED_EXTENSIONS.some((ext) => name.endsWith(ext))) {
    return `${file.name}: use CSV, Excel (.xlsx), JSON or Parquet.`;
  }
  if (file.size === 0) return `${file.name} is empty.`;
  if (file.size > MAX_UPLOAD_BYTES) return `${file.name} is larger than 1 GB.`;
  return null;
}

export interface StatusMeta {
  label: string;
  /** Pill fill, text and ring. Text stays foreground-coloured for contrast; the dot carries hue. */
  tone: string;
  dot: string;
  /** Still working: show a pulse. */
  busy: boolean;
}

const STATUS: Record<DatasetStatus, StatusMeta> = {
  ready: { label: "Ready", tone: "bg-chart-4/12 text-foreground ring-chart-4/30", dot: "bg-chart-4", busy: false },
  processing: { label: "Processing", tone: "bg-chart-3/15 text-foreground ring-chart-3/30", dot: "bg-chart-3", busy: true },
  uploaded: { label: "Queued", tone: "bg-chart-3/15 text-foreground ring-chart-3/30", dot: "bg-chart-3", busy: true },
  failed: { label: "Failed", tone: "bg-destructive/10 text-destructive ring-destructive/25", dot: "bg-destructive", busy: false },
};

export function statusMeta(status: DatasetStatus): StatusMeta {
  return (
    STATUS[status] ?? {
      label: status,
      tone: "bg-muted text-muted-foreground ring-border",
      dot: "bg-muted-foreground",
      busy: false,
    }
  );
}

export interface DtypeMeta {
  label: string;
  icon: LucideIcon;
}

/** A friendly name and icon for a pandas dtype string (int64, object, datetime64[ns, UTC], ...). */
export function dtypeMeta(dtype: string): DtypeMeta {
  const d = dtype.toLowerCase();
  if (/^u?int|^float|^complex|^decimal/.test(d)) return { label: "Number", icon: HashIcon };
  if (d.startsWith("bool")) return { label: "Boolean", icon: ToggleLeftIcon };
  if (d.startsWith("datetime") || d.startsWith("date") || d.startsWith("period")) {
    return { label: "Date/time", icon: CalendarIcon };
  }
  if (d.startsWith("timedelta")) return { label: "Duration", icon: TimerIcon };
  if (d.startsWith("category")) return { label: "Category", icon: TagsIcon };
  return { label: "Text", icon: TypeIcon };
}

export interface ProfileSummary {
  missing: number;
  cells: number;
  /** Share of all cells that are missing, 0..1. */
  missingShare: number;
  columnsWithMissing: number;
}

export function summarizeProfile(rowCount: number, columns: ProfileColumn[]): ProfileSummary {
  const missing = columns.reduce((sum, c) => sum + c.null_count, 0);
  const cells = rowCount * columns.length;
  return {
    missing,
    cells,
    missingShare: cells > 0 ? missing / cells : 0,
    columnsWithMissing: columns.filter((c) => c.null_count > 0).length,
  };
}

/** "12.5%" with sensible precision for small shares ("<0.1%"). */
export function formatShare(share: number): string {
  if (share === 0) return "0%";
  if (share < 0.001) return "<0.1%";
  return `${(share * 100).toFixed(share < 0.1 ? 1 : 0)}%`;
}

const MIDNIGHT = /^(\d{4}-\d{2}-\d{2})[T ]00:00(?::00(?:\.0+)?)?(?:Z|[+-]00:?00)?$/;

/** Text for a sample cell (objects as JSON, null as empty, midnight timestamps as dates). */
export function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(value);
  const text = String(value);
  return MIDNIGHT.exec(text)?.[1] ?? text;
}

/**
 * Grid column width in px from the header and the longest sample value (13px Geist averages
 * about 7.5px a character), so short columns stay compact and dates are not clipped.
 */
export function gridColumnWidth(name: string, values: readonly unknown[]): number {
  const longest = values.reduce<number>((max, value) => Math.max(max, formatCell(value).length), 0);
  const header = name.length * 7.5 + 52; // icon + padding
  const content = longest * 7.5 + 28;
  return Math.round(Math.min(360, Math.max(90, header, content)));
}
