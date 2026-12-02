/**
 * Renders an agent-written Vega-Lite spec. Loaded lazily (vega is large). The spec may never
 * load anything: it is checked for "url" keys, and embedded with the blocking loader and the
 * CSP-safe AST expression interpreter (no eval / new Function).
 */
import { useEffect, useRef, useState } from "react";
import type { View } from "vega";
import embed, { type VisualizationSpec } from "vega-embed";

import { useTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { safeEmbedOptions } from "@/lib/vega";

import { chartTheme, containsUrlKey, fitsContainer, prepareSpec, readChartColors, vegaConfig } from "./vega-spec";

export interface VegaChartProps {
  spec: Record<string, unknown>;
  className?: string;
  /** Called with the Vega view once rendered (for PNG/SVG export), and null on teardown. */
  onView?: (view: View | null) => void;
  label?: string;
}

export default function VegaChart({ spec, className, onView, label }: VegaChartProps) {
  const ref = useRef<HTMLDivElement>(null);
  const { resolvedTheme } = useTheme();
  const [error, setError] = useState<string | null>(null);
  const onViewRef = useRef(onView);
  onViewRef.current = onView;

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    if (containsUrlKey(spec)) {
      setError("This chart tried to load external data, so it was blocked.");
      return;
    }
    let cancelled = false;
    let finalize: (() => void) | null = null;
    let observer: ResizeObserver | null = null;
    setError(null);
    void (async () => {
      // Read the palette after the theme change has been applied to <html>.
      await Promise.resolve();
      const theme = chartTheme(resolvedTheme, readChartColors(document.documentElement));
      try {
        const result = await embed(element, prepareSpec(spec, label ?? "Interactive chart") as VisualizationSpec, {
          ...safeEmbedOptions(resolvedTheme),
          config: vegaConfig(theme),
        });
        if (cancelled) {
          result.finalize();
          return;
        }
        finalize = result.finalize;
        onViewRef.current?.(result.view);
        if (fitsContainer(spec) && typeof ResizeObserver === "function") {
          // Vega-Lite's width: "container" re-measures only on window resize, so a chart did
          // not refit when the results panel or sidebar changed its column (it was scaled
          // down instead, with tiny text). Refit whenever the container itself resizes.
          const view = result.view;
          let lastWidth = element.clientWidth;
          observer = new ResizeObserver(() => {
            const width = element.clientWidth;
            if (width <= 0 || Math.abs(width - lastWidth) < 2) return;
            lastWidth = width;
            void view.width(width).runAsync().catch(() => undefined);
          });
          observer.observe(element);
        }
      } catch {
        if (!cancelled) setError("This chart could not be drawn.");
      }
    })();
    return () => {
      cancelled = true;
      observer?.disconnect();
      onViewRef.current?.(null);
      finalize?.();
    };
  }, [spec, resolvedTheme, label]);

  return (
    <div className={cn("w-full", className)}>
      {error ? (
        <p role="alert" className="rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
          {error}
        </p>
      ) : null}
      {/* Vega sets role="graphics-document" and the aria-label (from the description) here. */}
      <div
        ref={ref}
        className={cn("w-full overflow-x-auto [&_svg]:h-auto [&_svg]:max-w-full", error && "hidden")}
      />
    </div>
  );
}
