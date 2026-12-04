/** Highlighted code with a copy button. Loaded lazily: shiki is large. */
import { WrapTextIcon } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
  CodeBlock,
  CodeBlockActions,
  CodeBlockCopyButton,
  CodeBlockFilename,
  CodeBlockHeader,
  CodeBlockTitle,
} from "@/components/ai-elements/code-block";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

export interface CodeViewProps {
  code: string;
  language?: "python" | "json";
  title?: string;
  className?: string;
}

export default function CodeView({ code, language = "python", title, className }: CodeViewProps) {
  const [wrap, setWrap] = useState(false);
  return (
    <CodeBlock
      code={code}
      language={language}
      className={cn(wrap && "[&_pre]:break-words [&_pre]:whitespace-pre-wrap", className)}
    >
      <CodeBlockHeader>
        <CodeBlockTitle>
          <CodeBlockFilename>{title ?? (language === "python" ? "Python" : "JSON")}</CodeBlockFilename>
        </CodeBlockTitle>
        <CodeBlockActions>
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            aria-label="Wrap long lines"
            aria-pressed={wrap}
            title={wrap ? "Don't wrap long lines" : "Wrap long lines"}
            onClick={() => setWrap((on) => !on)}
            className={cn(wrap && "bg-accent text-accent-foreground")}
          >
            <WrapTextIcon />
          </Button>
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
