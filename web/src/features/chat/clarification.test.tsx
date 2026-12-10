import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { TooltipProvider } from "@/components/ui/tooltip";

import { AssistantTurn } from "./MessageViews";
import { PanelContext } from "./panel";
import { applyEvent, newLiveTurn } from "./turn";

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <PanelContext.Provider value={() => undefined}>{ui}</PanelContext.Provider>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("clarifying questions", () => {
  it("reads the question and its options from the answer event", () => {
    const turn = applyEvent(newLiveTurn("What was revenue?", 0), {
      event: "answer",
      data: {
        message_id: "m1",
        content: "Gross or net sales?",
        clarification: { question: "Gross or net sales?", options: ["Gross", "Net", ""] },
      },
    });
    expect(turn.answer?.clarification).toEqual({ question: "Gross or net sales?", options: ["Gross", "Net"] });
  });

  it("ignores a malformed clarification", () => {
    const turn = applyEvent(newLiveTurn("q", 0), {
      event: "answer",
      data: { message_id: "m1", content: "Done.", clarification: { options: "Gross" } },
    });
    expect(turn.answer?.clarification).toBeNull();
  });

  it("offers the options as one-click replies, without a verification badge", () => {
    const onAsk = vi.fn();
    wrap(
      <AssistantTurn
        panelKey="m1"
        conversationId="c1"
        entries={[]}
        artifacts={[]}
        content="Gross or net sales?"
        verified={false}
        messageId="m1"
        options={["Gross", "Net"]}
        followUps={["Not shown"]}
        onAsk={onAsk}
      />,
    );
    const replies = screen.getByRole("region", { name: "Replies" });
    expect(replies).toHaveTextContent("Choose one");
    expect(screen.queryByText("Not shown")).not.toBeInTheDocument();
    expect(screen.queryByText("Not verified")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Net" }));
    expect(onAsk).toHaveBeenCalledWith("Net");
  });
});
