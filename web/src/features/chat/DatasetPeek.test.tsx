import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { configureClient } from "@/api/client";
import { MessageResponse } from "@/components/ai-elements/message";

import { useDatasetCode } from "./DatasetPeek";

vi.mock("@/features/datasets/DatasetGrid", () => ({
  default: ({ rows }: { rows: unknown[] }) => <div>grid with {rows.length} rows</div>,
}));

const DETAIL = {
  id: "d1",
  name: "Regional sales",
  status: "ready",
  profile: {
    row_count: 72,
    column_count: 2,
    columns: [{ name: "region", dtype: "object" }],
    sample_rows: [{ region: "South" }, { region: "North" }],
  },
};

function Answer({ text }: { text: string }) {
  const components = useDatasetCode([{ id: "d1", name: "Regional sales" }]);
  return <MessageResponse components={components}>{text}</MessageResponse>;
}

function renderAnswer(text: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <Answer text={text} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(DETAIL), { status: 200 })));
  configureClient({ getToken: async () => "tok", getWorkspaceId: () => "ws" });
});
afterEach(() => vi.unstubAllGlobals());

describe("dataset names in answers", () => {
  it("open a preview of the dataset", async () => {
    renderAnswer("I loaded `df_regional_sales` and grouped by `region`.");

    expect(screen.getByText("region").tagName).toBe("CODE"); // other code is unchanged
    fireEvent.click(screen.getByRole("button", { name: "Preview Regional sales" }));

    expect(await screen.findByRole("dialog", { name: "Regional sales" })).toBeInTheDocument();
    expect(await screen.findByText("grid with 2 rows")).toBeInTheDocument();
    expect(screen.getByText(/72 rows, 2 columns\. Showing the first 2\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open dataset/ })).toHaveAttribute("href", "/datasets/d1");
  });

  it("leave other names alone", () => {
    renderAnswer("No dataset here: `df_other`.");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });
});
