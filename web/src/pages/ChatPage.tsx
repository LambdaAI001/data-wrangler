import { MotionConfig } from "motion/react";
import { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router";

import { ResizableHandle, ResizablePanel, ResizablePanelGroup } from "@/components/ui/resizable";
import { Sheet, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";
import { ConversationSidebar } from "@/features/chat/ConversationSidebar";
import { ConversationView } from "@/features/chat/ConversationView";
import { NewChat } from "@/features/chat/NewChat";
import { PanelContext, type PanelState } from "@/features/chat/panel";
import { ResultsPanel, ResultsSheet } from "@/features/chat/ResultsPanel";
import { useIsMobile } from "@/lib/hooks/use-mobile";

// Kept for existing imports; the turn model lives in features/chat/turn.
export { applyEvent } from "@/features/chat/turn";

function initialQuestionFrom(state: unknown): string | null {
  if (typeof state !== "object" || state === null || !("question" in state)) return null;
  const question = (state as { question: unknown }).question;
  return typeof question === "string" && question.trim() ? question : null;
}

/**
 * The chat: conversation list, the conversation (or the welcome screen), and a resizable
 * results panel for charts, code and output (a sheet on narrow screens).
 */
export function ChatPage() {
  const { conversationId } = useParams();
  const location = useLocation();
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const [panel, setPanel] = useState<PanelState | null>(null);
  const [listOpen, setListOpen] = useState(false);
  const initialQuestion = initialQuestionFrom(location.state);

  useEffect(() => setPanel(null), [conversationId]);

  const clearInitialQuestion = useCallback(() => {
    // Drop the router state so a reload does not send the question again.
    void navigate(location.pathname, { replace: true, state: null });
  }, [navigate, location.pathname]);

  const openList = useCallback(() => setListOpen(true), []);

  const main = conversationId ? (
    <ConversationView
      key={conversationId}
      id={conversationId}
      initialQuestion={initialQuestion}
      onInitialQuestionSent={clearInitialQuestion}
      onOpenList={openList}
    />
  ) : (
    <NewChat onOpenList={openList} />
  );

  return (
    <MotionConfig reducedMotion="user">
      <PanelContext.Provider value={setPanel}>
        <div className="flex min-h-0 flex-1 overflow-hidden bg-background text-foreground">
          <aside className="hidden w-64 shrink-0 border-r bg-muted/30 md:flex md:flex-col">
            <ConversationSidebar activeId={conversationId} className="flex-1" />
          </aside>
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
          <Sheet open={listOpen} onOpenChange={setListOpen}>
            <SheetContent side="left" className="w-72 gap-0 p-0">
              <SheetTitle className="sr-only">Conversations</SheetTitle>
              <SheetDescription className="sr-only">Your conversations in this workspace.</SheetDescription>
              <ConversationSidebar activeId={conversationId} onNavigate={() => setListOpen(false)} className="pt-12" />
            </SheetContent>
          </Sheet>
        </div>
      </PanelContext.Provider>
    </MotionConfig>
  );
}
