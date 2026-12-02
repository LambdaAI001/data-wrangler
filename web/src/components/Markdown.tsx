import { MessageResponse } from "@/components/ai-elements/message";
import { cn } from "@/lib/utils";

/**
 * Model-written markdown, rendered with Streamdown under the app's safe settings
 * (safeStreamdownProps): raw HTML is never rendered, links are limited to http(s) and mailto,
 * and images are blocked, so an answer cannot inject script or load remote content.
 */
export function Markdown({ children, className }: { children: string; className?: string }) {
  return <MessageResponse className={cn("text-sm leading-relaxed", className)}>{children}</MessageResponse>;
}
