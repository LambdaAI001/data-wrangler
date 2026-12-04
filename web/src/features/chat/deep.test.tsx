import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { TooltipProvider } from "@/components/ui/tooltip";

import { setAnalysisMode } from "./analysis-mode";
import { PlanRow, ReviewRow } from "./AnalysisSteps";
import { ModeToggle } from "./ComposerParts";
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

describe("deep analysis", () => {
  beforeEach(() => setAnalysisMode("quick"));

  it("keeps the plan and the review from the stream", () => {
    let turn = applyEvent(newLiveTurn("q", 0), { event: "plan", data: { steps: ["Check data", "Fit model"] } });
    turn = applyEvent(turn, { event: "review", data: { ok: false, issues: ["Add a CI"], revised: true } });
    expect(turn.plan).toEqual(["Check data", "Fit model"]);
    expect(turn.review).toEqual({ ok: false, issues: ["Add a CI"], revised: true });
  });

  it("switches mode and remembers it", () => {
    wrap(<ModeToggle />);
    expect(screen.getByRole("radio", { name: /Quick/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("radio", { name: /Deep/ }));
    expect(screen.getByRole("radio", { name: /Deep/ })).toHaveAttribute("aria-checked", "true");
    expect(localStorage.getItem("bella.analysisMode")).toBe("deep");
  });

  it("shows the plan steps and the review's issues", () => {
    wrap(
      <ol>
        <li>
          <PlanRow steps={["Check data", "Fit model"]} />
        </li>
        <li>
          <ReviewRow review={{ ok: false, issues: ["Add a CI"], revised: true }} />
        </li>
      </ol>,
    );
    expect(screen.getByText(/2 steps/)).toBeInTheDocument();
    expect(screen.getByText(/1 issue found, answer revised/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Analysis plan/ }));
    expect(screen.getByRole("list", { name: "Analysis plan" })).toHaveTextContent("Fit model");
    fireEvent.click(screen.getByRole("button", { name: /Self-review/ }));
    expect(screen.getByRole("list", { name: "Review issues" })).toHaveTextContent("Add a CI");
  });

  it("marks a deep answer with a badge", () => {
    wrap(
      <AssistantTurn
        panelKey="m1"
        conversationId="c1"
        entries={[]}
        artifacts={[]}
        content="Done."
        verified
        plan={["Check data"]}
        review={{ ok: true, issues: [], revised: false }}
      />,
    );
    expect(screen.getByText("Deep analysis")).toBeInTheDocument();
  });
});
