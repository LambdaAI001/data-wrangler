/** Turning raw audit events into something a workspace admin can read. */
import type { AuditEvent } from "../../api/types";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** "dataset.deleted" -> "Dataset deleted". */
export function humanizeAction(action: string): string {
  const text = action.replace(/[._]/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** "dataset_ids" -> "Datasets", "max_chars" -> "Max chars". */
export function detailLabel(key: string): string {
  const base = key.endsWith("_ids") ? `${key.slice(0, -4)}s` : key.endsWith("_id") ? key.slice(0, -3) : key;
  return humanizeAction(base);
}

/** A detail value in words: no JSON, no full UUIDs. */
export function detailValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString("en-US");
  if (typeof value === "string") return UUID.test(value) ? value.slice(0, 8) : value;
  if (Array.isArray(value)) {
    if (value.length === 0) return "None";
    if (value.every((v) => typeof v === "string" && UUID.test(v))) {
      return value.length === 1 ? "1 item" : `${value.length} items`;
    }
    return value.map(detailValue).join(", ");
  }
  if (typeof value === "object") {
    if (Object.keys(value).length === 0) return "None";
    return Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => `${detailLabel(k)}: ${detailValue(v)}`)
      .join(", ");
  }
  return String(value);
}

/** Where the event's resource lives in the app, if it has a page. */
export function resourceHref(event: AuditEvent): string | null {
  if (!event.resource_id) return null;
  if (event.resource_type === "dataset") return `/datasets/${event.resource_id}`;
  if (event.resource_type === "conversation" && event.action !== "conversation.deleted") {
    return `/chat/${event.resource_id}`;
  }
  return null;
}

export type AuditPeriod = "all" | "day" | "week" | "month";

export const PERIOD_LABELS: Record<AuditPeriod, string> = {
  all: "Any time",
  day: "Last 24 hours",
  week: "Last 7 days",
  month: "Last 30 days",
};

const PERIOD_MS: Record<Exclude<AuditPeriod, "all">, number> = {
  day: 86_400_000,
  week: 7 * 86_400_000,
  month: 30 * 86_400_000,
};

export interface AuditFilter {
  /** Actor id, "system" for events with no actor, or "" for everyone. */
  actor: string;
  /** Exact action, or "" for every action. */
  action: string;
  period: AuditPeriod;
}

export const NO_FILTER: AuditFilter = { actor: "", action: "", period: "all" };

/** Actions the server records, so the filter offers them before any has been loaded. */
export const AUDIT_ACTIONS = [
  "connection.created",
  "connection.deleted",
  "connection.updated",
  "conversation.created",
  "conversation.deleted",
  "conversation.exported",
  "conversation.updated",
  "dataset.column_notes_updated",
  "dataset.deleted",
  "dataset.imported",
  "dataset.processed",
  "dataset.refreshed",
  "dataset.uploaded",
  "glossary.term_created",
  "glossary.term_deleted",
  "glossary.term_updated",
  "member.added",
  "member.removed",
  "member.role_changed",
  "message.created",
  "message.feedback",
  "privacy.masked",
  "privacy.revealed",
  "workspace.created",
  "workspace.updated",
] as const;

/** Query string for one page of the audit log: the server applies the filters. */
export function auditQuery(filter: AuditFilter, limit: number, before: string | undefined, now: number): string {
  const params = new URLSearchParams({ limit: String(limit) });
  if (before) params.set("before", before);
  if (filter.actor) params.set("actor", filter.actor);
  if (filter.action) params.set("action", filter.action);
  if (filter.period !== "all") params.set("since", new Date(now - PERIOD_MS[filter.period]).toISOString());
  return params.toString();
}
