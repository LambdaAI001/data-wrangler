import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";

import { configureClient } from "@/api/client";
import { TooltipProvider } from "@/components/ui/tooltip";

import { RelatedQuestions, SourcesRow } from "./AnswerExtras";
import { ArtifactViewer } from "./ArtifactViewer";
import { Composer } from "./Composer";
import { metaRows } from "./AnswerFooter";
import { AssistantTurn, formatMeta } from "./MessageViews";
import { PanelContext, type PanelState } from "./panel";
import { STOPPED_MESSAGE, type Step } from "./turn";

function wrap(ui: ReactNode, openPanel: (state: PanelState) => void = () => undefined) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <TooltipProvider>
          <PanelContext.Provider value={openPanel}>{ui}</PanelContext.Provider>
        </TooltipProvider>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe("Composer", () => {
  const datasets = [
    { id: "d1", name: "sales.csv" },
    { id: "d2", name: "claims.xlsx" },
  ];

  it("sends on Enter, not on Shift+Enter, and clears itself", () => {
    const onSend = vi.fn();
    wrap(<Composer onSend={onSend} busy={false} mentionOptions={datasets} />);
    const box = screen.getByLabelText("Message Bella");
    fireEvent.change(box, { target: { value: "Top regions?" } });
    fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
    expect(onSend).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("Top regions?");
    expect(box).toHaveValue("");
  });

  it("does not send while a turn is running, and offers Stop", () => {
    const onSend = vi.fn();
    const onStop = vi.fn();
    wrap(<Composer onSend={onSend} busy onStop={onStop} mentionOptions={datasets} />);
    const box = screen.getByLabelText("Message Bella");
    fireEvent.change(box, { target: { value: "next question" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).not.toHaveBeenCalled();
    expect(box).toHaveValue("next question");
    fireEvent.click(screen.getByRole("button", { name: "Stop this answer" }));
    expect(onStop).toHaveBeenCalled();
  });

  it("cannot be stopped twice while stopping", () => {
    wrap(<Composer onSend={vi.fn()} busy stopping onStop={vi.fn()} mentionOptions={datasets} />);
    expect(screen.getByRole("button", { name: "Stopping this answer" })).toBeDisabled();
  });

  it("turns an @ mention into a dataset hint", () => {
    const onSend = vi.fn();
    wrap(<Composer onSend={onSend} busy={false} mentionOptions={datasets} />);
    const box = screen.getByLabelText("Message Bella") as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: "@sal", selectionStart: 4 } });
    expect(screen.getByRole("listbox", { name: "Datasets" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "sales.csv" })).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(screen.getByRole("button", { name: "Remove sales.csv" })).toBeInTheDocument();
    fireEvent.change(box, { target: { value: "monthly trend?" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onSend).toHaveBeenCalledWith("Using @sales.csv: monthly trend?");
  });
});

describe("AssistantTurn", () => {
  const steps: Step[] = [
    { kind: "step", callId: "c1", tool: "list_datasets", args: {}, status: "done", durationMs: 20 },
    { kind: "step", callId: "c2", tool: "run_python", args: { code: "print(1)" }, output: "1", status: "done", durationMs: 1234 },
  ];

  it("shows a stopped answer as the user's choice, not a failure", () => {
    const onRewrite = vi.fn();
    wrap(
      <AssistantTurn
        panelKey="m1"
        conversationId="conv"
        entries={steps}
        artifacts={[]}
        content=""
        error={STOPPED_MESSAGE}
        onRewrite={onRewrite}
      />,
    );
    expect(screen.getByText(STOPPED_MESSAGE)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Ask again/ }));
    expect(onRewrite).toHaveBeenCalled();
  });

  it("shows the live plan with step states", () => {
    wrap(
      <AssistantTurn
        panelKey="live"
        conversationId="conv"
        entries={[...steps, { kind: "step", callId: "c3", tool: "run_python", args: {}, status: "running" }]}
        artifacts={[]}
        content=""
        live
        placeholder={<span>thinking</span>}
      />,
    );
    expect(screen.getByText("Looked up datasets")).toBeInTheDocument();
    expect(screen.getByText("Ran code")).toBeInTheDocument();
    expect(screen.getByText("(1.2 s)")).toBeInTheDocument();
    expect(screen.getByText("Running code")).toBeInTheDocument();
    expect(screen.getByLabelText("Running")).toBeInTheDocument();
    expect(screen.getByText("thinking")).toBeInTheDocument();
  });

  it("opens the code in the results panel from the verified badge", async () => {
    const openPanel = vi.fn();
    wrap(
      <AssistantTurn
        panelKey="m1"
        conversationId="conv"
        entries={steps}
        artifacts={[]}
        content="Revenue grew **12%**."
        verified
        meta={{ model: "nim", promptTokens: 1000, completionTokens: 234, costUsd: "0.0012", latencyMs: 4200 }}
      />,
      openPanel,
    );
    await screen.findByText("12%");
    expect(screen.getByText("Worked through 2 steps")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Verified by code/ }));
    expect(openPanel).toHaveBeenCalledWith(
      expect.objectContaining({ key: "m1", tab: "code", steps }),
    );
    expect(screen.getByRole("button", { name: "Answer details: nim · 1,234 tokens · $0.0012 · 4.2 s" })).toBeInTheDocument();
  });

  it("labels a reply that used no data, instead of calling it unverified", async () => {
    const answerWith = (entries: Step[]) => (
      <AssistantTurn panelKey="m2" conversationId="conv" entries={entries} artifacts={[]} content="Glad that helped." />
    );
    const { rerender } = wrap(answerWith([]));
    await screen.findByText("Glad that helped.");
    expect(screen.getByText("No data used")).toBeInTheDocument();
    expect(screen.queryByText("Not verified")).not.toBeInTheDocument();
    // Looked at the data but ran no code: still flagged.
    rerender(
      <MemoryRouter>
        <QueryClientProvider client={new QueryClient()}>
          <TooltipProvider>
            {answerWith([{ kind: "step", callId: "c1", tool: "list_datasets", args: {}, status: "done" }])}
          </TooltipProvider>
        </QueryClientProvider>
      </MemoryRouter>,
    );
    expect(screen.getByText("Not verified")).toBeInTheDocument();
  });

  it("formats partial metadata", () => {
    expect(formatMeta({ model: null, promptTokens: null, completionTokens: null, costUsd: null, latencyMs: 900 })).toBe("0.9 s");
  });
});

describe("ArtifactViewer", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    configureClient({ getToken: async () => "tok", getWorkspaceId: () => "ws" });
    URL.createObjectURL = vi.fn(() => "blob:chart");
    URL.revokeObjectURL = vi.fn();
  });

  afterEach(() => vi.unstubAllGlobals());

  it("renders a PNG artifact as an image, fetched with auth", async () => {
    fetchMock.mockResolvedValue(new Response(new Blob(["png"]), { headers: { "Content-Type": "image/png" } }));
    const onOpen = vi.fn();
    wrap(<ArtifactViewer artifactId="a1" onOpen={onOpen} />);
    const img = await screen.findByRole("img", { name: "Chart produced by the analysis" });
    expect(img).toHaveAttribute("src", "blob:chart");
    expect(fetchMock.mock.calls[0]?.[0]).toMatch(/\/api\/v1\/artifacts\/a1$/);
    expect(new Headers(fetchMock.mock.calls[0]?.[1]?.headers).get("Authorization")).toBe("Bearer tok");
    fireEvent.click(screen.getByRole("button", { name: "Show this chart" }));
    expect(onOpen).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Download image" })).toBeInTheDocument();
  });

  it("enlarges an inline chart on click instead of repeating it in the panel", async () => {
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    fetchMock.mockImplementation(async () => new Response(new Blob(["png"]), { headers: { "Content-Type": "image/png" } }));
    wrap(<ArtifactViewer artifactId="a1" />);
    await screen.findByRole("img", { name: "Chart produced by the analysis" });
    fireEvent.click(screen.getByRole("button", { name: "Enlarge chart" }));
    expect(await screen.findByRole("dialog", { name: "Chart" })).toBeInTheDocument();
  });

  it("refuses a Vega-Lite spec that loads external data", async () => {
    const spec = { mark: "bar", data: { url: "https://evil.example/data.csv" } };
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify(spec), { headers: { "Content-Type": "application/vnd.vegalite.v5+json" } }),
    );
    wrap(<ArtifactViewer artifactId="a2" />);
    expect(await screen.findByRole("alert", {}, { timeout: 10_000 })).toHaveTextContent("blocked");
    // PNG and SVG are labeled items in one download menu.
    expect(screen.getByRole("button", { name: "Download chart" })).toHaveAttribute("aria-haspopup", "menu");
  });

  it("shows a placeholder when the artifact cannot be loaded", async () => {
    fetchMock.mockResolvedValue(Response.json({ error: { message: "gone" } }, { status: 404 }));
    wrap(<ArtifactViewer artifactId="a3" />);
    await waitFor(() => expect(screen.getByText("Chart unavailable.")).toBeInTheDocument());
  });
});


describe("answer extras", () => {
  it("asks a related question when it is clicked", () => {
    const onAsk = vi.fn();
    wrap(<RelatedQuestions questions={["Which region grew fastest?", "Show 2024 only"]} onAsk={onAsk} />);
    fireEvent.click(screen.getByRole("button", { name: /Which region grew fastest/ }));
    expect(onAsk).toHaveBeenCalledWith("Which region grew fastest?");
  });

  it("links each source to its dataset and hides when there are none", () => {
    const { container } = wrap(<SourcesRow datasets={[]} />);
    expect(container).toBeEmptyDOMElement();
    wrap(<SourcesRow datasets={[{ id: "d1", name: "e2e_regional_sales" }]} />);
    expect(screen.getByRole("link", { name: /e2e_regional_sales/ })).toHaveAttribute("href", "/datasets/d1");
  });
});

describe("answer details", () => {
  it("lists time, tokens, cost, model and whether follow-ups are included", () => {
    expect(
      metaRows({
        model: "m",
        promptTokens: 50,
        completionTokens: 19,
        costUsd: "0.0012",
        latencyMs: 4200,
        includesFollowUps: true,
      }),
    ).toEqual([
      ["Time", "4.2 s"],
      ["Tokens", "69"],
      ["Cost", "$0.0012"],
      ["Model", "m"],
      ["Includes", "Follow-up suggestions"],
    ]);
  });
});
