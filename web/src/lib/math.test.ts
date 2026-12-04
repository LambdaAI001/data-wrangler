import cases from "./math-cases.json";
import { looksLikeMath, normalizeMath } from "./math";

describe("normalizeMath (shared cases with the export renderer)", () => {
  it.each(cases)("$name", ({ in: input, out }) => {
    expect(normalizeMath(input)).toBe(out);
  });

  it("is idempotent", () => {
    for (const { in: input } of cases) {
      const once = normalizeMath(input);
      expect(normalizeMath(once)).toBe(once);
    }
  });
});

describe("looksLikeMath", () => {
  it("accepts formulas and rejects money and prose", () => {
    expect(looksLikeMath("\\alpha")).toBe(true);
    expect(looksLikeMath("x_i")).toBe(true);
    expect(looksLikeMath("p < 0.05")).toBe(true);
    expect(looksLikeMath("10,000 to ~")).toBe(false);
    expect(looksLikeMath(" more than the ")).toBe(false);
    expect(looksLikeMath("hello world")).toBe(false);
  });
});
