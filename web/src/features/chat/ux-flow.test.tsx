import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import type { ConversationSummary, Dataset, Role } from "@/api/types";
import { DatasetCard, askAboutHref } from "@/features/datasets/DatasetCard";
import { filterDatasets } from "@/features/datasets/dataset-list";

import { groupConversations } from "./conversation-groups";
import { ScopeMenu } from "./ScopeMenu";
import { WelcomeDatasets, visibleDatasets } from "./WelcomeDatasets";

let role: Role = "member";
vi.mock("@/hooks", async (original) => ({
  ...(await original<typeof import("@/hooks")>()),
  useWorkspace: () => ({ workspace: { id: "w" }, role }),
}));

function dataset(id: string, name: string, extra: Partial<Dataset> = {}): Dataset {
  return {
    id,
    name,
    original_filename: `${name}.csv`,
    content_type: "text/csv",
    size_bytes: 10,
    sheet_name: null,
    upload_group_id: id,
    status: "ready",
    connection_id: null,
    row_count: 10,
    column_count: 2,
    error_message: null,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    ...extra,
  };
}

// Newest first, as the API lists them.
const READY = ["e", "d", "c", "b", "a"].map((id) => dataset(id, `Set ${id.toUpperCase()}`));

function welcome(props: Partial<Parameters<typeof WelcomeDatasets>[0]> = {}) {
  return render(
    <MemoryRouter>
      <WelcomeDatasets ready={READY} loading={false} selected={[]} onToggle={vi.fn()} onUseAll={vi.fn()} {...props} />
    </MemoryRouter>,
  );
}

describe("welcome screen datasets", () => {
  it("shows the three newest, with a link to all of them", () => {
    welcome();
    expect(screen.getAllByRole("button", { pressed: false }).map((b) => b.textContent)).toEqual(["Set E", "Set D", "Set C"]);
    expect(screen.getByRole("link", { name: /See all 5 datasets/ })).toHaveAttribute("href", "/datasets");
  });

  it("keeps an older picked dataset visible", () => {
    expect(visibleDatasets(READY, ["a"]).map((d) => d.id)).toEqual(["e", "d", "c", "a"]);
    welcome({ selected: ["a"] });
    expect(screen.getByRole("button", { name: "Set A" })).toHaveAttribute("aria-pressed", "true");
  });

  it("guides a new workspace, and tells viewers who can add data", () => {
    role = "member";
    const { unmount } = welcome({ ready: [] });
    expect(screen.getByRole("link", { name: /Upload or import data/ })).toHaveAttribute("href", "/datasets");
    unmount();
    role = "viewer";
    welcome({ ready: [] });
    expect(screen.queryByRole("link", { name: /Upload/ })).not.toBeInTheDocument();
    expect(screen.getByText(/Ask a member or admin to upload/)).toBeInTheDocument();
    role = "member";
  });
});

describe("dataset list", () => {
  it("offers Ask on ready datasets only", () => {
    const { rerender } = render(
      <MemoryRouter>
        <DatasetCard dataset={READY[0]!} />
      </MemoryRouter>,
    );
    expect(screen.getByRole("link", { name: "Ask about Set E" })).toHaveAttribute("href", askAboutHref("e"));
    expect(screen.getByRole("link", { name: "Set E" })).toHaveAttribute("href", "/datasets/e");
    rerender(
      <MemoryRouter>
        <DatasetCard dataset={{ ...READY[0]!, status: "processing" }} />
      </MemoryRouter>,
    );
    expect(screen.queryByRole("link", { name: /Ask about/ })).not.toBeInTheDocument();
  });

  it("searches names and files, and sorts", () => {
    const items = [
      dataset("1", "claims", { original_filename: "q3.xlsx", row_count: 5, created_at: "2026-12-01T00:00:00Z" }),
      dataset("2", "Budget", { row_count: 50, created_at: "2026-12-03T00:00:00Z" }),
      dataset("3", "assets", { row_count: null, created_at: "2026-12-02T00:00:00Z" }),
    ];
    expect(filterDatasets(items, "Q3", "recent").map((d) => d.id)).toEqual(["1"]);
    expect(filterDatasets(items, "", "recent").map((d) => d.id)).toEqual(["2", "3", "1"]);
    expect(filterDatasets(items, "", "name").map((d) => d.name)).toEqual(["assets", "Budget", "claims"]);
    expect(filterDatasets(items, "", "rows").map((d) => d.id)).toEqual(["2", "1", "3"]);
  });
});

describe("conversation history", () => {
  it("lists pinned conversations first, in their own group", () => {
    const now = new Date("2026-12-04T12:00:00");
    const item = (id: string, pinned: boolean): ConversationSummary => ({
      id,
      title: id,
      message_count: 2,
      pinned_at: pinned ? "2026-11-01T00:00:00Z" : null,
      created_at: "2026-11-01T00:00:00Z",
      last_activity_at: pinned ? "2026-11-01T00:00:00Z" : "2026-12-04T09:00:00",
    });
    const groups = groupConversations([item("old pinned", true), item("today", false)], now);
    expect(groups.map((g) => [g.label, g.items.map((c) => c.id)])).toEqual([
      ["Pinned", ["old pinned"]],
      ["Today", ["today"]],
    ]);
  });
});

describe("conversation scope", () => {
  it("lists the chat's datasets and starts a new chat with the ones that still exist", () => {
    render(
      <MemoryRouter>
        <ScopeMenu datasetIds={["d", "gone"]} datasets={READY} />
      </MemoryRouter>,
    );
    const trigger = screen.getByRole("button", { name: "Datasets in this chat: 2 datasets" });
    fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false });
    expect(screen.getByRole("menuitem", { name: /Set D/ })).toHaveAttribute("href", "/datasets/d");
    expect(screen.getByRole("menuitem", { name: /A removed dataset/ })).toHaveAttribute("aria-disabled", "true");
    expect(screen.getByRole("menuitem", { name: /New chat with different datasets/ })).toHaveAttribute(
      "href",
      "/chat?datasets=d",
    );
  });
});
