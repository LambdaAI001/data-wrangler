import type { AuditEvent } from "../../api/types";
import { AUDIT_PAGE_SIZE, humanizeAction, nextAuditCursor } from "./Audit";
import { parseBudget } from "./BudgetDialog";
import { budgetState, formatCost } from "./Usage";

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
