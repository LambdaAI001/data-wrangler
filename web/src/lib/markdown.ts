import { code } from "@streamdown/code";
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
 * - Only the code-highlighting plugin is enabled (no mermaid, math or CJK bundles).
 */
export const streamdownPlugins: NonNullable<StreamdownProps["plugins"]> = { code };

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
