import { MotionConfig } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";

import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { ConversationView } from "@/features/chat/ConversationView";
import { NewChat } from "@/features/chat/NewChat";
import { PanelContext, type PanelState } from "@/features/chat/panel";
import { ResultsPanel, ResultsSheet } from "@/features/chat/ResultsPanel";
import { useIsMobile } from "@/lib/hooks/use-mobile";

function initialQuestionFrom(state: unknown): string | null {
  if (typeof state !== "object" || state === null || !("question" in state)) return null;
  const question = (state as { question: unknown }).question;
  return typeof question === "string" && question.trim() ? question : null;
}

/**
 * The chat: the conversation (or the welcome screen), and a resizable
 * results panel for charts, code and output (a sheet on narrow screens).
 */
export function ChatPage() {
  const { conversationId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const [panel, setPanel] = useState<PanelState | null>(null);
  const initialQuestion = initialQuestionFrom(location.state);

  useEffect(() => setPanel(null), [conversationId]);

  const clearInitialQuestion = useCallback(() => {
    // Drop the router state so a reload does not send the question again.
    void navigate(location.pathname, { replace: true, state: null });
  }, [navigate, location.pathname]);

  const main = conversationId ? (
    <ConversationView
      key={conversationId}
      id={conversationId}
      initialQuestion={initialQuestion}
      onInitialQuestionSent={clearInitialQuestion}
    />
  ) : (
    <NewChat />
  );

  return (
    <MotionConfig reducedMotion="user">
      <PanelContext.Provider value={setPanel}>
        <div className="flex min-h-0 flex-1 overflow-hidden bg-background text-foreground">
          <ResizablePanelGroup orientation="horizontal" className="min-w-0 flex-1">
            <ResizablePanel id="chat" minSize="35" className="min-w-0">
              {main}
            </ResizablePanel>
            {panel && !isMobile && (
              <>
                <ResizableHandle withHandle aria-label="Resize results panel" />
                <ResizablePanel id="results" defaultSize="40" minSize="25" maxSize="70" className="min-w-0">
                  <ResultsPanel state={panel} onChange={setPanel} onClose={() => setPanel(null)} />
                </ResizablePanel>
              </>
            )}
          </ResizablePanelGroup>
          {isMobile && <ResultsSheet state={panel} onChange={setPanel} onClose={() => setPanel(null)} />}
        </div>
      </PanelContext.Provider>
    </MotionConfig>
  );
}
