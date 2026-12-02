import type { Loader } from "vega";
import type { EmbedOptions } from "vega-embed";
import { expressionInterpreter } from "vega-interpreter";

/** True for artifact content types that carry a Vega-Lite spec (application/vnd.vegalite.v5+json). */
export function isVegaLiteContentType(contentType: string | null | undefined): boolean {
  if (!contentType) return false;
  const base = contentType.split(";")[0]?.trim().toLowerCase() ?? "";
  return base.startsWith("application/vnd.vegalite") && base.endsWith("+json");
}

function refuse(what: string): Promise<never> {
  return Promise.reject(new Error(`Chart specs may not load external resources (${what}).`));
}

/**
 * A Vega loader that refuses every network and file load. Specs from the agent must have their
 * data inlined; anything that tries to fetch (data URLs, images, topojson) fails instead.
 */
export const blockingVegaLoader: Loader = {
  load: (uri) => refuse(uri),
  sanitize: (uri) => refuse(uri),
  http: (uri) => refuse(uri),
  file: (filename) => refuse(filename),
};

/**
 * vega-embed options for untrusted specs: no network loads, the CSP-safe expression
 * interpreter instead of `new Function`, and no action menu (export goes through the app).
 */
export function safeEmbedOptions(theme: "light" | "dark"): EmbedOptions {
  return {
    loader: blockingVegaLoader,
    ast: true,
    expr: expressionInterpreter,
    actions: false,
    renderer: "svg",
    theme: theme === "dark" ? "dark" : undefined,
  };
}
