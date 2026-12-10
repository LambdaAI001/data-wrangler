import type { AuditEvent } from "../../api/types";
import { AUDIT_PAGE_SIZE, humanizeAction, nextAuditCursor } from "./Audit";
import { parseBudget } from "./BudgetDialog";
import { groupSizeSummary, parseGroupSize } from "./SmallGroups";
import { budgetState, costHint, formatCost } from "./Usage";
import { NO_FILTER, auditQuery, detailLabel, detailValue, resourceHref } from "./audit-format";

describe("parseBudget", () => {
  it("treats blank as no budget", () => {
    expect(parseBudget("")).toEqual({ ok: true, budget: null });
    expect(parseBudget("   ")).toEqual({ ok: true, budget: null });
  });

  it("accepts whole numbers with separators", () => {
    expect(parseBudget("1,000,000")).toEqual({ ok: true, budget: 1_000_000 });
    expect(parseBudget("2 500")).toEqual({ ok: true, budget: 2500 });
    expect(parseBudget("0")).toEqual({ ok: true, budget: 0 });
  });

  it("rejects negatives, decimals and text", () => {
    expect(parseBudget("-5").ok).toBe(false);
    expect(parseBudget("1.5").ok).toBe(false);
    expect(parseBudget("lots").ok).toBe(false);
    expect(parseBudget("9".repeat(20)).ok).toBe(false);
  });
});

describe("parseGroupSize", () => {
  it("accepts whole numbers from 0 to 100", () => {
    expect(parseGroupSize(" 0 ")).toEqual({ ok: true, size: 0 });
    expect(parseGroupSize("10")).toEqual({ ok: true, size: 10 });
    expect(parseGroupSize("100")).toEqual({ ok: true, size: 100 });
  });

  it("rejects blanks, decimals, negatives and sizes over 100", () => {
    for (const text of ["", "2.5", "-1", "five", "101"]) {
      expect(parseGroupSize(text).ok).toBe(false);
    }
  });
});

describe("groupSizeSummary", () => {
  it("says which minimum applies and where it comes from", () => {
    expect(groupSizeSummary(null, 5)).toMatch(/fewer than 5 rows .*Bella's default/);
    expect(groupSizeSummary(10, 5)).toMatch(/fewer than 10 rows .*set for this workspace/);
    expect(groupSizeSummary(0, 5)).toMatch(/^Off \(set for this workspace\)/);
  });
});

describe("budgetState", () => {
  it("is null without a budget", () => {
    expect(budgetState(100, null)).toBeNull();
  });

  it("warns at 80% and caps the bar at 100%", () => {
    expect(budgetState(50, 100)).toEqual({ percent: 50, level: "ok" });
    expect(budgetState(85, 100)).toEqual({ percent: 85, level: "warning" });
    expect(budgetState(150, 100)).toEqual({ percent: 100, level: "over" });
    expect(budgetState(1, 0)).toEqual({ percent: 100, level: "over" });
    expect(budgetState(0, 0)).toEqual({ percent: 0, level: "ok" });
  });
});

describe("formatCost", () => {
  it("shows cents, or more precision for tiny costs", () => {
    expect(formatCost(null)).toBe("–");
    expect(formatCost("1.234")).toBe("$1.23");
    expect(formatCost("0.0012")).toBe("$0.0012");
    expect(formatCost("0")).toBe("$0.00");
  });
});

function event(id: number, createdAt: string): AuditEvent {
  return {
    id: `e${id}`,
    created_at: createdAt,
    actor_id: null,
    action: "dataset.deleted",
    resource_type: "dataset",
    resource_id: null,
    details: {},
  };
}

describe("audit paging", () => {
  it("uses the oldest event's time as the next 'before' cursor", () => {
    const page = Array.from({ length: AUDIT_PAGE_SIZE }, (_, i) =>
      event(i, new Date(Date.UTC(2026, 11, 2, 12, 0, AUDIT_PAGE_SIZE - i)).toISOString()),
    );
    expect(nextAuditCursor(page)).toBe(page.at(-1)!.created_at);
  });

  it("stops when a page comes back short", () => {
    expect(nextAuditCursor([event(1, "2026-12-01T00:00:00Z")])).toBeUndefined();
    expect(nextAuditCursor([])).toBeUndefined();
  });

  it("humanizes action names", () => {
    expect(humanizeAction("dataset.deleted")).toBe("Dataset deleted");
    expect(humanizeAction("member_role.changed")).toBe("Member role changed");
  });
});

describe("readable audit events", () => {
  const id = "3f2a1b9c-0000-4000-8000-000000000000";
  const ev = (over: Partial<AuditEvent>): AuditEvent => ({
    id: "e",
    actor_id: "u1",
    action: "dataset.deleted",
    resource_type: "dataset",
    resource_id: id,
    details: {},
    created_at: "2026-12-04T10:00:00Z",
    ...over,
  });

  it("labels keys and values in words, not JSON or full ids", () => {
    expect(detailLabel("dataset_ids")).toBe("Datasets");
    expect(detailLabel("max_chars")).toBe("Max chars");
    expect(detailValue([id, id])).toBe("2 items");
    expect(detailValue(id)).toBe("3f2a1b9c");
    expect(detailValue(true)).toBe("Yes");
    expect(detailValue(12000)).toBe("12,000");
    expect(detailValue({ renamed: true })).toBe("Renamed: Yes");
    expect(detailValue({})).toBe("None");
  });

  it("links to resources that still have a page", () => {
    expect(resourceHref(ev({}))).toBe(`/datasets/${id}`);
    expect(resourceHref(ev({ resource_type: "conversation", action: "conversation.created" }))).toBe(`/chat/${id}`);
    expect(resourceHref(ev({ resource_type: "conversation", action: "conversation.deleted" }))).toBeNull();
  });

  it("asks the server to filter by person, action and period", () => {
    const now = new Date("2026-12-04T12:00:00Z").getTime();
    expect(auditQuery(NO_FILTER, 50, undefined, now)).toBe("limit=50");
    const query = new URLSearchParams(
      auditQuery({ actor: "system", action: "dataset.deleted", period: "week" }, 50, "2026-12-01T00:00:00Z", now),
    );
    expect(Object.fromEntries(query)).toEqual({
      limit: "50",
      before: "2026-12-01T00:00:00Z",
      actor: "system",
      action: "dataset.deleted",
      since: "2026-11-27T12:00:00.000Z",
    });
  });
});

describe("costHint", () => {
  it("says why a cost is missing or partial", () => {
    expect(costHint("1.00", 0)).toBe("At list prices");
    expect(costHint(null, 34)).toMatch(/^No price is set.*BELLA_LLM_PRICES/);
    expect(costHint("0.50", 1)).toMatch(/^Leaves out 1 answer whose model/);
  });
});
