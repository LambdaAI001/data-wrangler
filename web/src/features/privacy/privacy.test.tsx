import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";

import type { PrivacyPolicy } from "@/api/types";
import { TooltipProvider } from "@/components/ui/tooltip";
import { applyEvent, newLiveTurn } from "@/features/chat/turn";

import { ModelViewSwitch } from "./ModelView";
import { PersonalDataNotice } from "./PersonalData";
import { entityLabel, splitPlaceholders, valuesLabel } from "./policy";
import { PrivacyStep } from "./PrivacyStep";

const POLICY: PrivacyPolicy = {
  enabled: true,
  engine: "Presidio",
  masked: [{ type: "PERSON", label: "Names", example: "Jane Wanjiru" }],
  not_masked: ["Dates"],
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
  it("shows the masked counts by type when the step is expanded", () => {
    wrap(<PrivacyStep summary={{ counts: { PERSON: 3 }, total: 3 }} />);
    fireEvent.click(screen.getByRole("button", { name: /Protected personal data/ }));
    expect(screen.getByRole("list", { name: "Masked values by type" })).toHaveTextContent("Names3");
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
