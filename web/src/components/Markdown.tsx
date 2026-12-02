import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/**
 * Model-written markdown. react-markdown never renders raw HTML (no rehype-raw) and
 * drops unsafe URLs such as javascript:, so an answer cannot inject script.
 */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="prose prose-stone max-w-none dark:prose-invert">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{children}</ReactMarkdown>
    </div>
  );
}
