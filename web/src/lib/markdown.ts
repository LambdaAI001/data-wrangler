import { code } from "@streamdown/code";
import { createMathPlugin } from "@streamdown/math";
import { harden } from "rehype-harden";
import { defaultRehypePlugins, type StreamdownProps } from "streamdown";

/**
 * Streamdown settings for model-written markdown. Every Streamdown in the app spreads these
 * AFTER its own props so a caller cannot turn them off:
 *
 * - Raw HTML is never rendered: `skipHtml` drops it and the `rehype-raw` plugin that
 *   Streamdown enables by default is left out.
 * - Links are limited to http(s) and mailto; images are blocked outright, so an answer
 *   cannot load a remote image (a common prompt-injection exfiltration channel). Charts and
 *   images reach the UI as artifacts, never as markdown images.
 * - Code highlighting and math are enabled (no mermaid or CJK bundles). Math is KaTeX with
 *   its safe defaults (`trust` off, so no \href or HTML commands) and only `$$…$$`
 *   counts as math, so "$" stays a currency sign; lib/math.ts rewrites other notations.
 */
export const streamdownPlugins: NonNullable<StreamdownProps["plugins"]> = {
  code,
  math: createMathPlugin({ singleDollarTextMath: false }),
};

const sanitize = defaultRehypePlugins.sanitize;

export const safeRehypePlugins: NonNullable<StreamdownProps["rehypePlugins"]> = [
  ...(sanitize ? [sanitize] : []),
  [
    harden,
    {
      // Relative links resolve against the app itself.
      defaultOrigin: typeof window === "undefined" ? "http://localhost" : window.location.origin,
      allowedLinkPrefixes: ["https://", "http://", "mailto:"],
      allowedProtocols: ["https", "http", "mailto"],
      allowedImagePrefixes: [],
      allowDataImages: false,
      imageBlockPolicy: "text-only",
    },
  ],
];

export const safeStreamdownProps = {
  skipHtml: true,
  rehypePlugins: safeRehypePlugins,
  plugins: streamdownPlugins,
} satisfies Partial<StreamdownProps>;
