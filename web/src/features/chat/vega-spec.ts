/**
 * Checks and theming for agent-written Vega-Lite specs. The backend already rejects specs
 * with a "url" key; the viewer checks again before embedding (defence in depth), and the
 * embed itself uses the blocking loader from @/lib/vega.
 */

/** True if any object in the spec has a "url" key (external data, images, topojson). */
export function containsUrlKey(value: unknown, depth = 0): boolean {
  if (depth > 64) return true; // absurdly deep: treat as unsafe
  if (Array.isArray(value)) return value.some((item) => containsUrlKey(item, depth + 1));
  if (typeof value === "object" && value !== null) {
    return Object.entries(value).some(
      ([key, item]) => key === "url" || containsUrlKey(item, depth + 1),
    );
  }
  return false;
}

/**
 * Text for the chart's accessible name. Vega puts the spec's `description` on the chart
 * container as its aria-label (overwriting any label we set), and falls back to the generic
 * "Vega visualization": use the description, else the title, else `fallback`.
 */
export function chartDescription(spec: Record<string, unknown>, fallback: string): string {
  const text = (value: unknown): string | null => {
    if (typeof value === "string") return value.trim() || null;
    if (Array.isArray(value)) return text(value.filter((v) => typeof v === "string").join(" "));
    return null;
  };
  const title = spec.title;
  return (
    text(spec.description) ??
    text(title) ??
    (typeof title === "object" && title !== null && "text" in title ? text((title as { text: unknown }).text) : null) ??
    fallback
  );
}

const MULTI_VIEW = ["hconcat", "vconcat", "concat", "facet", "repeat"];

/**
 * True for a single-view spec whose width is unset, a fixed number or "container": those are
 * drawn at the width of their column. (Agents often write width: 700, which overflowed the chat
 * column and was then scaled down with unreadable text.) Step widths and multi-view specs keep
 * their own layout.
 */
export function fitsContainer(spec: Record<string, unknown>): boolean {
  if (MULTI_VIEW.some((key) => key in spec)) return false;
  const width = spec.width;
  return width === undefined || typeof width === "number" || width === "container";
}

/** The spec as embedded: fitted to its container when possible, and with a description. */
export function prepareSpec(spec: Record<string, unknown>, label: string): Record<string, unknown> {
  const described = { ...spec, description: chartDescription(spec, label) };
  if (!fitsContainer(spec)) return described;
  return { ...described, width: "container", autosize: spec.autosize ?? { type: "fit-x", contains: "padding" } };
}

/** Britam chart palette from the theme tokens (--chart-1 … --chart-5), with fallbacks. */
export const FALLBACK_CHART_COLORS = ["#0049AD", "#0891B2", "#D97706", "#0D9488", "#E61E22"];

export function readChartColors(root: Element | null): string[] {
  if (!root || typeof getComputedStyle !== "function") return FALLBACK_CHART_COLORS;
  const style = getComputedStyle(root);
  const colors = [1, 2, 3, 4, 5].map((i) => style.getPropertyValue(`--chart-${i}`).trim());
  return colors.every(Boolean) ? colors : FALLBACK_CHART_COLORS;
}

export interface ChartTheme {
  colors: string[];
  foreground: string;
  muted: string;
  grid: string;
}

const LIGHT = { foreground: "#1f2937", muted: "#6b7280", grid: "#e5e7eb" };
const DARK = { foreground: "#e5e7eb", muted: "#9ca3af", grid: "#374151" };

export function chartTheme(mode: "light" | "dark", colors: string[]): ChartTheme {
  return { colors, ...(mode === "dark" ? DARK : LIGHT) };
}

/** Vega config: brand categorical range, transparent background, app font, quiet axes. */
export function vegaConfig(theme: ChartTheme): Record<string, unknown> {
  const font = "Geist Variable, ui-sans-serif, system-ui, sans-serif";
  return {
    background: "transparent",
    font,
    range: { category: theme.colors },
    mark: { color: theme.colors[0] },
    view: { stroke: "transparent" },
    axis: {
      labelColor: theme.muted,
      titleColor: theme.foreground,
      gridColor: theme.grid,
      domainColor: theme.grid,
      tickColor: theme.grid,
      labelFont: font,
      titleFont: font,
      labelFontSize: 11,
      titleFontSize: 11,
      titleFontWeight: 500,
    },
    // Narrow columns (side panel, phones) cannot fit every category label: drop the ones
    // that would overlap rather than print an unreadable smear.
    axisX: { labelOverlap: "greedy", labelSeparation: 4 },
    legend: {
      labelColor: theme.muted,
      titleColor: theme.foreground,
      labelFont: font,
      titleFont: font,
      labelFontSize: 11,
      titleFontSize: 11,
      titleFontWeight: 500,
    },
    title: { color: theme.foreground, font, anchor: "start", fontSize: 14, fontWeight: 600, offset: 12 },
  };
}
