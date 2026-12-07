/**
 * The data behind a chart, as CSV. Charts are Vega-Lite specs with their data inline
 * (Altair puts it under top-level `datasets`; hand-written specs use `data.values`), so the
 * rows are already in the browser: no request is needed.
 */

export interface ChartTable {
  name: string;
  rows: Record<string, unknown>[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asRows(value: unknown): Record<string, unknown>[] | null {
  return Array.isArray(value) && value.length > 0 && value.every(isRecord) ? value : null;
}

/** Every table of rows in the spec, in the order found (named datasets first). */
export function chartTables(spec: Record<string, unknown>): ChartTable[] {
  const tables: ChartTable[] = [];
  const seen = new Set<unknown>();
  const add = (name: string, value: unknown) => {
    const rows = asRows(value);
    if (rows && !seen.has(value)) {
      seen.add(value);
      tables.push({ name, rows });
    }
  };
  if (isRecord(spec.datasets)) {
    for (const [name, rows] of Object.entries(spec.datasets)) add(name, rows);
  }
  const walk = (node: unknown) => {
    if (Array.isArray(node)) return node.forEach(walk);
    if (!isRecord(node)) return;
    const data = node.data;
    if (isRecord(data)) add(typeof data.name === "string" ? data.name : `data-${tables.length + 1}`, data.values);
    for (const [key, child] of Object.entries(node)) if (key !== "datasets" && key !== "data") walk(child);
  };
  walk(spec);
  return tables;
}

// A text cell starting with one of these is run as a formula by spreadsheet apps.
const FORMULA_START = /^[=+\-@\t\r]/;

function cell(value: unknown): string {
  if (value === null || value === undefined) return "";
  let text = typeof value === "object" ? JSON.stringify(value) : String(value);
  if (typeof value === "string" && FORMULA_START.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** RFC 4180 CSV with a header of every column seen, and a BOM so Excel reads it as UTF-8. */
export function toCsv(rows: readonly Record<string, unknown>[]): string {
  const columns: string[] = [];
  const known = new Set<string>();
  for (const row of rows) {
    for (const key of Object.keys(row)) {
      if (!known.has(key)) {
        known.add(key);
        columns.push(key);
      }
    }
  }
  const lines = [columns.map(cell).join(","), ...rows.map((row) => columns.map((c) => cell(row[c])).join(","))];
  return `﻿${lines.join("\r\n")}\r\n`;
}
