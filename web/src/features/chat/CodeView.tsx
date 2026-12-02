/** Highlighted code with a copy button. Loaded lazily: shiki is large. */
import { toast } from "sonner";

import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockCopyButton,
  CodeBlockFilename,
  CodeBlockHeader,
  CodeBlockTitle,
} from "@/components/ai-elements/code-block";

export interface CodeViewProps {
  code: string;
  language?: "python" | "json";
  title?: string;
  className?: string;
}

export default function CodeView({ code, language = "python", title, className }: CodeViewProps) {
  return (
    <CodeBlock code={code} language={language} className={className}>
      <CodeBlockHeader>
        <CodeBlockTitle>
          <CodeBlockFilename>{title ?? (language === "python" ? "Python" : "JSON")}</CodeBlockFilename>
        </CodeBlockTitle>
        <CodeBlockActions>
          <CodeBlockCopyButton
            aria-label="Copy code"
            onCopy={() => toast.success("Code copied")}
            onError={() => toast.error("Could not copy the code")}
          />
        </CodeBlockActions>
      </CodeBlockHeader>
    </CodeBlock>
  );
}
