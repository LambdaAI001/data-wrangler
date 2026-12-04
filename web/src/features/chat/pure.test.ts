import type { ConversationSummary } from "@/api/types";

import { conversationTitle, groupConversations } from "./conversation-groups";
import { buildQuestion, filterMentionOptions, findMentionQuery, removeMentionQuery } from "./mentions";
import { codeSteps, focusFirst } from "./panel";
import { columnKind, GENERIC_SUGGESTIONS, questionsFor, suggestQuestions } from "./suggestions";
import { applyEvent, datasetsUsed, datasetVariable, newLiveTurn, type Step } from "./turn";
import { isAcceptedFile, uploadState } from "./uploads";
import { chartTheme, containsUrlKey, FALLBACK_CHART_COLORS, readChartColors, vegaConfig } from "./vega-spec";

describe("suggestions", () => {
  const sales = {
    name: "sales.csv",
    columns: [
      { name: "order_id", dtype: "int64" },
      { name: "order_date", dtype: "datetime64[ns]" },
      { name: "region", dtype: "object" },
      { name: "product", dtype: "object" },
      { name: "revenue", dtype: "float64" },
      { name: "units", dtype: "int64" },
    ],
  };

  it("classifies columns", () => {
    expect(columnKind("order_id", "int64")).toBe("other");
    expect(columnKind("order_date", "datetime64[ns, UTC]")).toBe("date");
    expect(columnKind("month", "object")).toBe("date");
    expect(columnKind("year", "int64")).toBe("date");
    expect(columnKind("revenue", "float64")).toBe("numeric");
    expect(columnKind("region", "object")).toBe("category");
    expect(columnKind("flag", "bool")).toBe("category");
    expect(columnKind("blob", "complex128")).toBe("other");
    expect(columnKind("Period", "float64")).toBe("date");
    expect(columnKind("Inst_sector_code", "int64")).toBe("other");
    expect(columnKind("Values", "str", 0.94)).toBe("numeric");
    expect(columnKind("Descriptor", "str", 0)).toBe("category");
    expect(columnKind("Unnamed: 0", "int64")).toBe("other");
    expect(columnKind("unnamed: 1", "str")).toBe("other");
  });

  it("builds trend, top-N and relationship questions from a profile", () => {
    expect(questionsFor(sales)).toEqual([
      "How has total revenue changed over time?",
      "Which region has the highest total revenue?",
      "Is revenue correlated with units?",
      "Compare average revenue across product",
      "Summarise sales.csv: what stands out?",
    ]);
  });

  it("handles category-only and numeric-only datasets", () => {
    expect(questionsFor({ name: "people", columns: [{ name: "team", dtype: "object" }] })[0]).toBe(
      "How are records in people distributed by team?",
    );
    expect(questionsFor({ name: "m", columns: [{ name: "score", dtype: "float64" }] })[0]).toBe(
      "Summarise the distribution of score",
    );
  });

  it("interleaves datasets, dedupes and caps", () => {
    const claims = {
      name: "claims",
      columns: [
        { name: "claim_amount", dtype: "float64" },
        { name: "branch", dtype: "string" },
      ],
    };
    const out = suggestQuestions([sales, claims], 4);
    expect(out).toEqual([
      "How has total revenue changed over time?",
      "Which branch has the highest total claim amount?",
      "Which region has the highest total revenue?",
      "Summarise claims: what stands out?",
    ]);
    expect(suggestQuestions([sales, sales], 10)).toEqual(questionsFor(sales));
  });

  it("falls back to generic questions", () => {
    expect(suggestQuestions([], 2)).toEqual(GENERIC_SUGGESTIONS.slice(0, 2));
  });
});

describe("groupConversations", () => {
  const now = new Date(2026, 11, 2, 15, 0, 0);
  const at = (days: number, hour = 10) => new Date(2026, 11, 2 - days, hour).toISOString();
  const c = (id: string, last: string, title: string | null = id): ConversationSummary => ({
    id,
    title,
    message_count: 1,
    created_at: last,
    last_activity_at: last,
  });

  it("groups by local day", () => {
    const groups = groupConversations(
      [c("a", at(0)), c("b", at(1)), c("c", at(3)), c("d", at(7, 9)), c("e", at(30)), c("f", "not a date")],
      now,
    );
    expect(groups.map((g) => [g.label, g.items.map((i) => i.id)])).toEqual([
      ["Today", ["a"]],
      ["Yesterday", ["b"]],
      ["Previous 7 days", ["c", "d"]],
      ["Older", ["e", "f"]],
    ]);
  });

  it("filters by title, case-insensitively, and drops empty groups", () => {
    const groups = groupConversations([c("a", at(0), "Sales trend"), c("b", at(1), "Claims")], now, " SALES ");
    expect(groups).toEqual([{ label: "Today", items: [expect.objectContaining({ id: "a" })] }]);
    expect(groupConversations([c("u", at(0), null)], now, "untitled")).toHaveLength(1);
  });

  it("titles untitled conversations", () => {
    expect(conversationTitle({ title: "  " })).toBe("Untitled conversation");
  });
});

describe("mentions", () => {
  it("finds the @word before the caret", () => {
    expect(findMentionQuery("show @sal", 9)).toEqual({ start: 5, query: "sal" });
    expect(findMentionQuery("@", 1)).toEqual({ start: 0, query: "" });
    expect(findMentionQuery("email a@b", 9)).toBeNull();
    expect(findMentionQuery("@sales then", 11)).toBeNull();
  });

  it("removes the typed mention", () => {
    expect(removeMentionQuery("show @sal now", { start: 5, query: "sal" })).toEqual({ text: "show  now", caret: 5 });
  });

  it("ranks prefix matches first", () => {
    const options = [{ name: "q1 sales" }, { name: "sales.csv" }, { name: "claims" }];
    expect(filterMentionOptions(options, "sal").map((o) => o.name)).toEqual(["sales.csv", "q1 sales"]);
    expect(filterMentionOptions(options, "", 2)).toHaveLength(2);
  });

  it("adds the datasets as a hint at the start of the question", () => {
    expect(buildQuestion("  top regions? ", [])).toBe("top regions?");
    expect(buildQuestion("top regions?", ["sales.csv"])).toBe("Using @sales.csv: top regions?");
    expect(buildQuestion("compare", ["a", "b", "c", "a"])).toBe("Using @a, @b and @c: compare");
    expect(buildQuestion("   ", ["a"])).toBe("");
  });
});

describe("Vega-Lite spec safety", () => {
  it("finds url keys anywhere in the spec", () => {
    expect(containsUrlKey({ data: { values: [{ a: 1 }] }, mark: "bar" })).toBe(false);
    expect(containsUrlKey({ data: { url: "https://evil.example/x.csv" } })).toBe(true);
    expect(containsUrlKey({ layer: [{ mark: "image" }, { encoding: { x: { url: 1 } } }] })).toBe(true);
    expect(containsUrlKey({ data: { values: [{ url: "just a value" }] } })).toBe(true);
    expect(containsUrlKey("url")).toBe(false);
  });

  it("treats absurdly nested specs as unsafe", () => {
    let spec: Record<string, unknown> = {};
    for (let i = 0; i < 100; i++) spec = { a: spec };
    expect(containsUrlKey(spec)).toBe(true);
  });

  it("themes charts with the brand palette", () => {
    const config = vegaConfig(chartTheme("dark", ["#111", "#222"]));
    expect(config.range).toEqual({ category: ["#111", "#222"] });
    expect(config.background).toBe("transparent");
    expect(readChartColors(null)).toBe(FALLBACK_CHART_COLORS);
    // jsdom has no theme tokens, so the fallback palette is used.
    expect(readChartColors(document.documentElement)).toBe(FALLBACK_CHART_COLORS);
  });
});

describe("results panel helpers", () => {
  const s = (callId: string, tool = "run_python"): Step => ({ kind: "step", callId, tool, args: {}, status: "done" });

  it("keeps only code steps and puts the focused one first", () => {
    expect(codeSteps([s("1", "list_datasets"), s("2"), s("3")]).map((x) => x.callId)).toEqual(["2", "3"]);
    expect(focusFirst([1, 2, 3], (n) => n === 3)).toEqual([3, 1, 2]);
  });
});

describe("uploads", () => {
  it("accepts the dataset file types", () => {
    expect(isAcceptedFile("Sales.CSV")).toBe(true);
    expect(isAcceptedFile("book.xlsx")).toBe(true);
    expect(isAcceptedFile("x.parquet")).toBe(true);
    expect(isAcceptedFile("notes.txt")).toBe(false);
  });

  it("derives the state of a multi-dataset upload", () => {
    const d = (status: string) => ({ status }) as never;
    expect(uploadState([])).toBe("processing");
    expect(uploadState([d("ready"), d("processing")])).toBe("processing");
    expect(uploadState([d("ready"), d("ready")])).toBe("ready");
    expect(uploadState([d("ready"), d("failed")])).toBe("failed");
  });
});

describe("sources and follow-ups", () => {
  const step = (code: string, status: Step["status"] = "done"): Step => ({
    kind: "step",
    callId: code,
    tool: "run_python",
    args: { code },
    status,
  });
  const datasets = [
    { id: "1", name: "annual-balance-sheets-2007-2025-provisional" },
    { id: "2", name: "e2e_regional_sales" },
    { id: "3", name: "Claims 2024" },
  ];

  it("names variables like the agent does", () => {
    expect(datasetVariable("annual-balance-sheets-2007-2025-provisional")).toBe(
      "df_annual_balance_sheets_2007_2025_provisional",
    );
    expect(datasetVariable("Claims 2024")).toBe("df_claims_2024");
    expect(datasetVariable("***")).toBe("df_data");
  });

  it("lists only datasets that successful code used", () => {
    const steps = [
      step("df_e2e_regional_sales.groupby('region').sum()"),
      step("sql('SELECT * FROM df_claims_2024_2')"),
      step("df_annual_balance_sheets_2007_2025_provisional.head()", "failed"),
    ];
    expect(datasetsUsed(steps, datasets).map((d) => d.id)).toEqual(["2", "3"]);
    expect(datasetsUsed([step("df_e2e_regional_salesX = 1")], datasets)).toEqual([]);
    expect(datasetsUsed([], datasets)).toEqual([]);
  });

  it("keeps up to three follow-up questions from the stream", () => {
    const turn = applyEvent(newLiveTurn("q", 0), {
      event: "follow_ups",
      data: { message_id: "m", questions: ["a?", "b?", "c?", "d?"] },
    });
    expect(turn.followUps).toEqual(["a?", "b?", "c?"]);
  });
});
