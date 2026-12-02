/** Regression tests for defects found in browser QA (see web/e2e). */
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";

import { TooltipProvider } from "@/components/ui/tooltip";
import { CommandPalette } from "@/features/shell/CommandPalette";
import { ThemeProvider } from "@/lib/theme";

vi.mock("../auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../auth")>();
  return {
    ...actual,
    useSession: () => ({
      user: null,
      loading: false,
      isPlatformAdmin: false,
      workspaceId: "w1",
      selectWorkspace: () => undefined,
      signIn: async () => undefined,
      signOut: async () => undefined,
    }),
  };
});

const { returnPathFrom } = await import("../auth");

describe("returnPathFrom (sign-in keeps the requested page)", () => {
  it("returns a saved in-app path", () => {
    expect(returnPathFrom({ returnTo: "/datasets/abc" })).toBe("/datasets/abc");
    expect(returnPathFrom({ returnTo: "/admin?tab=users" })).toBe("/admin?tab=users");
  });

  it("falls back to /chat for anything else", () => {
    expect(returnPathFrom(undefined)).toBe("/chat");
    expect(returnPathFrom(null)).toBe("/chat");
    expect(returnPathFrom({})).toBe("/chat");
    expect(returnPathFrom({ returnTo: 42 })).toBe("/chat");
    expect(returnPathFrom({ returnTo: "/" })).toBe("/chat");
    expect(returnPathFrom({ returnTo: "/callback?code=x" })).toBe("/chat");
  });

  it("never redirects off the site", () => {
    expect(returnPathFrom({ returnTo: "https://evil.example/" })).toBe("/chat");
    expect(returnPathFrom({ returnTo: "//evil.example/" })).toBe("/chat");
    expect(returnPathFrom({ returnTo: "/\\evil.example/" })).toBe("/chat");
    expect(returnPathFrom({ returnTo: "javascript:alert(1)" })).toBe("/chat");
  });
});

describe("CommandPalette", () => {
  it("opens without crashing and filters its items", () => {
    // cmdk needs these in jsdom.
    globalThis.ResizeObserver ??= class {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as unknown as typeof ResizeObserver;
    Element.prototype.scrollIntoView ??= () => undefined;

    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ThemeProvider>
          <TooltipProvider>
            <MemoryRouter>
              <CommandPalette open onOpenChange={() => undefined} items={[]} workspaces={[]} currentWorkspace={null} />
            </MemoryRouter>
          </TooltipProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );
    const input = screen.getByPlaceholderText("Search or jump to…");
    expect(screen.getByText("New conversation")).toBeInTheDocument();
    fireEvent.change(input, { target: { value: "upload" } });
    expect(screen.getByText("Upload a dataset")).toBeInTheDocument();
    expect(screen.queryByText("New conversation")).not.toBeInTheDocument();
  });
});

describe("chartDescription (the Vega chart's accessible name)", () => {
  it("prefers the description, then the title, then the fallback", async () => {
    const { chartDescription } = await import("@/features/chat/vega-spec");
    expect(chartDescription({ description: "Sales by region", title: "T" }, "x")).toBe("Sales by region");
    expect(chartDescription({ title: "Monthly sales" }, "x")).toBe("Monthly sales");
    expect(chartDescription({ title: { text: ["Monthly", "sales"] } }, "x")).toBe("Monthly sales");
    expect(chartDescription({ title: { text: "  " } }, "Chart")).toBe("Chart");
    expect(chartDescription({}, "Chart")).toBe("Chart");
  });
});

describe("prepareSpec (charts fit the chat column)", () => {
  it("fits single views with no width, a fixed width or a container width", async () => {
    const { prepareSpec } = await import("@/features/chat/vega-spec");
    for (const width of [undefined, 700, "container"]) {
      const out = prepareSpec({ mark: "line", title: "Sales", ...(width === undefined ? {} : { width }) }, "Chart");
      expect(out.width).toBe("container");
      expect(out.autosize).toEqual({ type: "fit-x", contains: "padding" });
      expect(out.description).toBe("Sales");
    }
  });

  it("keeps step widths and multi-view layouts as written", async () => {
    const { prepareSpec } = await import("@/features/chat/vega-spec");
    expect(prepareSpec({ mark: "bar", width: { step: 20 } }, "Chart").width).toEqual({ step: 20 });
    const concat = prepareSpec({ hconcat: [{ mark: "bar", width: 200 }] }, "Chart");
    expect(concat.width).toBeUndefined();
    expect(concat.description).toBe("Chart");
  });
});

describe("conversationTitle", () => {
  it("marks a title the API cut at 80 characters", async () => {
    const { conversationTitle } = await import("@/features/chat/conversation-groups");
    const cut = "Show monthly sales by region as a line chart and tell me which region grew faste";
    expect(cut).toHaveLength(80);
    expect(conversationTitle({ title: cut })).toBe(
      "Show monthly sales by region as a line chart and tell me which region grew…",
    );
    expect(conversationTitle({ title: "Short question?" })).toBe("Short question?");
  });
});
