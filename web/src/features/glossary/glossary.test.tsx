import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

import type { GlossaryTerm } from "@/api/types";
import { ColumnNote } from "@/features/datasets/ColumnNote";

import { filterTerms, parseSynonyms, termPayload, validateTerm } from "./glossary";
import { TermDialog } from "./TermDialog";

const term = (t: string, definition: string, synonyms: string[] = []): GlossaryTerm => ({
  id: t,
  term: t,
  definition,
  synonyms,
  created_at: "2026-12-04T00:00:00Z",
  updated_at: "2026-12-04T00:00:00Z",
});

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

describe("glossary helpers", () => {
  it("cleans other names", () => {
    expect(parseSynonyms(" LR, claims  ratio,, lr, Loss ratio", "Loss ratio")).toEqual(["LR", "claims ratio"]);
    expect(parseSynonyms("")).toEqual([]);
  });

  it("validates like the API", () => {
    expect(validateTerm({ term: " ", definition: "", synonyms: "" })).toEqual({
      term: "Enter the term.",
      definition: "Say how your organisation defines it.",
    });
    expect(validateTerm({ term: "x".repeat(121), definition: "ok", synonyms: "" }).term).toMatch(/120/);
    const many = Array.from({ length: 11 }, (_, i) => `n${i}`).join(",");
    expect(validateTerm({ term: "LR", definition: "ok", synonyms: many }).synonyms).toMatch(/10/);
    expect(validateTerm({ term: "LR", definition: "ok", synonyms: "loss ratio" })).toEqual({});
  });

  it("builds the request body", () => {
    expect(termPayload({ term: " Loss  ratio ", definition: " Claims / premium ", synonyms: "LR" })).toEqual({
      term: "Loss ratio",
      definition: "Claims / premium",
      synonyms: ["LR"],
    });
  });

  it("searches names, other names and definitions", () => {
    const terms = [term("Loss ratio", "Claims paid / earned premium", ["LR"]), term("Churn", "No purchase for 180 days")];
    expect(filterTerms(terms, "lr").map((t) => t.term)).toEqual(["Loss ratio"]);
    expect(filterTerms(terms, "180 purchase").map((t) => t.term)).toEqual(["Churn"]);
    expect(filterTerms(terms, "  ")).toHaveLength(2);
  });
});

describe("glossary UI", () => {
  it("shows field errors instead of sending an empty term", async () => {
    wrap(<TermDialog term={null} trigger={<button>Add term</button>} />);
    fireEvent.click(screen.getByRole("button", { name: "Add term" }));
    fireEvent.click(await screen.findByRole("button", { name: "Add term" }));
    expect(await screen.findByText("Enter the term.")).toBeInTheDocument();
    expect(screen.getByLabelText("Term")).toHaveAttribute("aria-invalid", "true");
  });

  it("edits a column description, read-only without permission", async () => {
    const save = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(<ColumnNote column="amount" note="" onSave={save} />);
    fireEvent.click(screen.getByRole("button", { name: "Add a description of amount" }));
    fireEvent.change(screen.getByLabelText("Description of amount"), { target: { value: " KES thousands " } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(save).toHaveBeenCalledWith("KES thousands"));

    rerender(<ColumnNote column="amount" note="KES thousands" />);
    expect(screen.getByText("KES thousands")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /description of amount/ })).not.toBeInTheDocument();
  });
});
