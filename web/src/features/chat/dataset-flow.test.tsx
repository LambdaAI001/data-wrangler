import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { SidebarProvider } from "@/components/ui/sidebar";
import { TooltipProvider } from "@/components/ui/tooltip";

import { conversationTitle } from "./conversation-groups";
import { splitQuestion } from "./mentions";
import { UserMessage } from "./MessageViews";
import { NewChat } from "./NewChat";

const DATASETS = [
  { id: "d1", name: "Claims 2025", status: "ready", row_count: 10 },
  { id: "d2", name: "Policies", status: "ready", row_count: 20 },
];

vi.mock("./ConversationView", () => ({
  useReadyDatasets: () => ({ data: DATASETS, isPending: false }),
}));

function renderNewChat(url = "/chat") {
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => undefined)));
  vi.stubGlobal(
    "matchMedia",
    vi.fn(() => ({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() })),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={[url]}>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <SidebarProvider>
            <NewChat />
          </SidebarProvider>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

afterEach(() => vi.unstubAllGlobals());

describe("dataset hint", () => {
  it("splits the hint from the question", () => {
    expect(splitQuestion("Using @Sample-Data - Healthcare: run a PCA")).toEqual({
      datasets: ["Sample-Data - Healthcare"],
      text: "run a PCA",
    });
    expect(splitQuestion("Using @a.csv, @b.csv and @c: compare")).toEqual({
      datasets: ["a.csv", "b.csv", "c"],
      text: "compare",
    });
    expect(splitQuestion("What is the LR?")).toEqual({ datasets: [], text: "What is the LR?" });
  });

  it("keeps the hint out of titles", () => {
    expect(conversationTitle({ title: "Using @Sample-Data - Healthcare: run a PCA" })).toBe("Run a PCA");
  });

  it("shows the hint as chips on the question", () => {
    render(<UserMessage content="Using @Claims 2025: top regions?" />);
    expect(within(screen.getByRole("list", { name: "Datasets mentioned" })).getByText("Claims 2025")).toBeInTheDocument();
    expect(screen.getByText("top regions?")).toBeInTheDocument();
    expect(screen.queryByText(/Using @/)).not.toBeInTheDocument();
  });
});

describe("welcome screen datasets", () => {
  it("puts a picked dataset in the message box, and unpicks it when the chip is removed", () => {
    renderNewChat();
    const pill = screen.getByRole("button", { name: "Policies" });
    fireEvent.click(pill);
    expect(pill).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Remove Policies" })).toBeInTheDocument();
    expect(screen.getByLabelText("Message Bella")).toHaveAttribute("placeholder", "Ask about Policies…");

    fireEvent.click(screen.getByRole("button", { name: "Remove Policies" }));
    expect(pill).toHaveAttribute("aria-pressed", "false");
  });

  it("starts with the datasets an 'Ask about it' link names", () => {
    renderNewChat("/chat?datasets=d1");
    expect(screen.getByRole("button", { name: "Remove Claims 2025" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Claims 2025" })).toHaveAttribute("aria-pressed", "true");
  });
});
