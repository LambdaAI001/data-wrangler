import { useEffect, useRef } from "react";
import { useStickToBottomContext } from "use-stick-to-bottom";

/** How long to keep the question in place while charts and tables above it finish loading. */
const SETTLE_MS = 2000;
const GAP_PX = 16;

/**
 * Opening a saved conversation shows its latest question at the top, so the answer reads from
 * its first line rather than its last. A question sent from here follows the answer down again.
 * Render inside `<Conversation>`; key it by conversation id.
 */
export function ScrollToLatestQuestion({ ready, live }: { ready: boolean; live: boolean }) {
  const { contentRef, scrollRef, scrollToBottom, stopScroll } = useStickToBottomContext();
  const placed = useRef(false);

  useEffect(() => {
    if (!ready || placed.current) return;
    placed.current = true;
    const content = contentRef.current;
    const scroller = scrollRef.current;
    if (live || !content || !scroller) return;
    const place = () => {
      const questions = content.querySelectorAll<HTMLElement>(".is-user");
      const latest = questions[questions.length - 1];
      if (!latest) return;
      const offset = latest.getBoundingClientRect().top - scroller.getBoundingClientRect().top;
      scroller.scrollTop = Math.max(0, scroller.scrollTop + offset - GAP_PX);
    };
    stopScroll();
    place();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(place);
    observer.observe(content);
    const settle = () => observer.disconnect();
    const timer = window.setTimeout(settle, SETTLE_MS);
    // The reader takes over as soon as they scroll themselves.
    const events = ["wheel", "touchstart", "keydown", "pointerdown"] as const;
    for (const name of events) scroller.addEventListener(name, settle, { once: true, passive: true });
    return () => {
      settle();
      window.clearTimeout(timer);
      for (const name of events) scroller.removeEventListener(name, settle);
    };
  }, [ready, live, contentRef, scrollRef, stopScroll]);

  useEffect(() => {
    if (live) void scrollToBottom();
  }, [live, scrollToBottom]);

  return null;
}
