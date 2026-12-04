/**
 * Math in model-written markdown, made safe for the renderer.
 *
 * The renderer (remark-math) only treats `$$…$$` as math, so a dollar sign stays money:
 * "$32,120" is never swallowed into a formula. Models also write `\(…\)`, `\[…\]` and
 * `$…$`; this rewrites them to `$$…$$` first. A `$…$` span becomes math only when it
 * looks like LaTeX (a command, a sub/superscript or a lone variable such as `$n = 11$`),
 * so prices pass through untouched. Code (fenced blocks and inline code) is left as is.
 *
 * Mirrors app/services/export_math.py (same rules, same test cases), so exports match the
 * chat.
 */

const FENCE = /^( {0,3})(`{3,}|~{3,})/;
const COMMAND = /\\[A-Za-z]+/;
const SCRIPT = /[\^_]/;
const VARIABLE = /^[A-Za-z](?:_\{?\w+\}?)?(?:\s*(?:=|<|>|\\le|\\ge|≤|≥)\s*[-+−]?\d[\d.,]*%?)?$/;

/** Whether the inside of a `$…$` span reads as a formula rather than money or prose. */
export function looksLikeMath(inner: string): boolean {
  if (inner.length > 300 || /^\s|\s$/.test(inner) || /^\d/.test(inner)) return false;
  return COMMAND.test(inner) || SCRIPT.test(inner) || VARIABLE.test(inner);
}

/** Rewrite the math in one stretch of prose (no code inside). */
function rewriteProse(text: string): string {
  // \[ … \] on lines of their own: display math, keeping the indentation (list items).
  let out = text.replace(
    /^([ \t]*)\\\[[ \t]*\n?([\s\S]+?)\n?[ \t]*\\\][ \t]*$/gm,
    (_m, indent: string, inner: string) => `${indent}$$\n${indent}${inner.trim()}\n${indent}$$`,
  );
  // \[ … \] and \( … \) inside a sentence: inline math.
  out = out.replace(/\\\[([\s\S]+?)\\\]/g, (_m, inner: string) => `$$${inner.trim()}$$`);
  out = out.replace(/\\\(([\s\S]+?)\\\)/g, (_m, inner: string) => `$$${inner.trim()}$$`);
  return rewriteSingleDollars(out);
}

/** `$x$` → `$$x$$` when it looks like a formula; money and existing `$$` stay as they are. */
function rewriteSingleDollars(text: string): string {
  let out = "";
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === "\\" && i + 1 < text.length) {
      out += text.slice(i, i + 2);
      i += 2;
      continue;
    }
    if (ch !== "$") {
      out += ch;
      i += 1;
      continue;
    }
    if (text[i + 1] === "$") {
      // An existing $$…$$ span: copy it whole.
      const end = text.indexOf("$$", i + 2);
      const stop = end === -1 ? text.length : end + 2;
      out += text.slice(i, stop);
      i = stop;
      continue;
    }
    const close = findClosingDollar(text, i + 1);
    if (close !== -1) {
      const inner = text.slice(i + 1, close);
      if (looksLikeMath(inner)) {
        out += `$$${inner}$$`;
        i = close + 1;
        continue;
      }
    }
    out += ch;
    i += 1;
  }
  return out;
}

function findClosingDollar(text: string, from: number): number {
  for (let j = from; j < text.length; j++) {
    const ch = text[j];
    if (ch === "\n") return -1;
    if (ch === "\\") {
      j += 1;
      continue;
    }
    if (ch === "$") {
      const next = text[j + 1] ?? "";
      // "$5 and $6": a dollar right before a digit opens money, it doesn't close math.
      return next === "$" || /\d/.test(next) ? -1 : j;
    }
  }
  return -1;
}

/** Rewrite prose segments only: inline code spans are copied unchanged. */
function rewriteOutsideInlineCode(text: string): string {
  const parts = text.split(/(`+[^`]*?`+)/g);
  return parts.map((part, index) => (index % 2 === 1 ? part : rewriteProse(part))).join("");
}

/** The markdown with every formula in `$$…$$` form, ready for the renderer. */
export function normalizeMath(markdown: string): string {
  if (!/[$\\]/.test(markdown)) return markdown;
  const lines = markdown.split("\n");
  const out: string[] = [];
  let prose: string[] = [];
  let fence: string | null = null;
  const flush = () => {
    if (prose.length) out.push(rewriteOutsideInlineCode(prose.join("\n")));
    prose = [];
  };
  for (const line of lines) {
    const match = FENCE.exec(line);
    if (fence === null && match?.[2]) {
      flush();
      fence = match[2];
      out.push(line);
    } else if (fence !== null) {
      out.push(line);
      if (line.trim().startsWith(fence)) fence = null;
    } else {
      prose.push(line);
    }
  }
  flush();
  return out.join("\n");
}
