import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import type { MaskedValue, PrivacyPolicy, PrivacySummary } from "@/api/types";
import { TooltipProvider } from "@/components/ui/tooltip";
import { configureClient } from "@/api/client";
import { applyEvent, newLiveTurn } from "@/features/chat/turn";

import { methodLabel } from "./MaskedValuesTable";
import { ModelViewSwitch } from "./ModelView";
import { PrivacyProvider } from "./PrivacyContext";
import { PersonalDataNotice } from "./PersonalData";
import { entityLabel, splitPlaceholders, valuesLabel } from "./policy";
import { PrivacyStep } from "./PrivacyStep";

const POLICY: PrivacyPolicy = {
  enabled: true,
  engine: "Presidio",
  masked: [{ type: "PERSON", label: "Names", example: "Jane Wanjiru" }],
  not_masked: ["Dates"],
  min_group_size_default: 5,
};

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client.setQueryData(["privacy-policy"], POLICY);
  return render(
    <QueryClientProvider client={client}>
      <TooltipProvider>{ui}</TooltipProvider>
    </QueryClientProvider>,
  );
}

describe("privacy helpers", () => {
  it("splits placeholders out of text", () => {
    expect(splitPlaceholders("Top: <PERSON_1> (<PHONE_NUMBER_12>) a<b")).toEqual([
      { text: "Top: ", placeholder: false },
      { text: "<PERSON_1>", placeholder: true },
      { text: " (", placeholder: false },
      { text: "<PHONE_NUMBER_12>", placeholder: true },
      { text: ") a<b", placeholder: false },
    ]);
  });

  it("labels entity types from the policy, with a readable fallback", () => {
    expect(entityLabel(POLICY, "PERSON")).toBe("Names");
    expect(entityLabel(POLICY, "KE_KRA_PIN")).toBe("Ke kra pin");
    expect(valuesLabel(1)).toBe("1 value");
    expect(valuesLabel(9)).toBe("9 values");
  });

  it("keeps the latest privacy counts from the stream", () => {
    const turn = applyEvent(newLiveTurn("q", 0), {
      event: "privacy",
      data: { counts: { PERSON: 3, BAD: "x" }, total: 3 },
    });
    expect(turn.privacy).toEqual({ counts: { PERSON: 3 }, total: 3 });
  });
});

describe("privacy components", () => {
  it("shows the masked counts by type for an answer without value details", () => {
    wrap(<PrivacyStep summary={{ counts: { PERSON: 3 }, total: 3 }} />);
    fireEvent.click(screen.getByRole("button", { name: /Protected personal data/ }));
    expect(screen.getByRole("group", { name: "Masked values by type" })).toHaveTextContent("Names3");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("switches between the user's view and what the AI saw", () => {
    wrap(
      <ModelViewSwitch modelOutput="Top: <PERSON_1>">
        <pre>Top: Jane Wanjiru</pre>
      </ModelViewSwitch>,
    );
    expect(screen.getByText("Top: Jane Wanjiru")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: /What the AI saw/ }));
    expect(screen.getByLabelText("Output as the AI model saw it")).toHaveTextContent("Top: <PERSON_1>");
    expect(screen.queryByText("Top: Jane Wanjiru")).not.toBeInTheDocument();
  });

  it("shows only the user's view when nothing was masked", () => {
    wrap(
      <ModelViewSwitch modelOutput={undefined}>
        <pre>42</pre>
      </ModelViewSwitch>,
    );
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("names the personal-data columns of a dataset", () => {
    wrap(
      <PersonalDataNotice
        columns={[
          { name: "insured", dtype: "str", null_count: 0, unique_count: 5, pii: "PERSON" },
          { name: "premium", dtype: "float64", null_count: 0, unique_count: 5 },
        ]}
      />,
    );
    expect(screen.getByText(/1 column holds personal data/)).toBeInTheDocument();
    expect(screen.getByText(/\(insured\)/)).toBeInTheDocument();
  });
});

const JANE: MaskedValue = {
  token: "<PERSON_1>",
  value: "Ja•• Wa•••••",
  entity: "PERSON",
  method: "column",
  detail: "claims.insured_name",
  score: 1,
};
const PHONE: MaskedValue = { token: "<PHONE_NUMBER_1>", value: "+254 ••• ••• 678", entity: "PHONE_NUMBER", method: "pattern", detail: null, score: 0.4 };
const SUMMARY: PrivacySummary = {
  counts: { PERSON: 1, PHONE_NUMBER: 1 },
  total: 2,
  values: [JANE, PHONE],
  truncated: false,
  question_seen: "What did <PERSON_1> claim?",
  revealed: false,
};

describe("masked values", () => {
  const fetchMock = vi.fn<typeof fetch>();

  beforeEach(() => {
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    configureClient({ getToken: async () => "tok", getWorkspaceId: () => "ws" });
  });

  afterEach(() => vi.unstubAllGlobals());

  function renderStep() {
    wrap(
      <PrivacyProvider summary={SUMMARY} conversationId="c1" messageId="m1">
        <PrivacyStep summary={SUMMARY} />
      </PrivacyProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: /Protected personal data/ }));
  }

  it("lists each value partly hidden, with what the AI saw and how it was found", () => {
    renderStep();
    const table = screen.getByRole("table");
    expect(table).toHaveTextContent("Ja•• Wa•••••");
    expect(table).toHaveTextContent("<PERSON_1>");
    expect(table).toHaveTextContent("Column scan · claims.insured_name");
    expect(table).toHaveTextContent("40%");
    expect(screen.getByText(/Your question, as the AI received it/)).toBeInTheDocument();
  });

  it("filters by type", () => {
    renderStep();
    fireEvent.click(screen.getByRole("button", { name: /^Phone/ }));
    expect(screen.getByRole("table")).not.toHaveTextContent("<PERSON_1>");
    expect(screen.getByRole("table")).toHaveTextContent("<PHONE_NUMBER_1>");
  });

  it("reveals the full values on request, and hides them again", async () => {
    fetchMock.mockResolvedValue(
      new Response(JSON.stringify({ values: [{ ...JANE, value: "Jane Wanjiru" }, PHONE] }), {
        headers: { "Content-Type": "application/json" },
      }),
    );
    renderStep();
    fireEvent.click(screen.getByRole("button", { name: /Reveal values/ }));
    expect(await screen.findByText("Jane Wanjiru")).toBeInTheDocument();
    expect(fetchMock.mock.calls[0]?.[0]).toMatch(/\/api\/v1\/privacy\/conversations\/c1\/messages\/m1\/reveal$/);
    fireEvent.click(screen.getByRole("button", { name: /Hide values/ }));
    expect(screen.queryByText("Jane Wanjiru")).not.toBeInTheDocument();
  });

  it("names how each value was found", () => {
    expect(methodLabel({ method: "name_recognition", detail: null })).toBe("Name recognition");
    expect(methodLabel({ method: "pattern", detail: null })).toBe("Pattern match");
  });
});
