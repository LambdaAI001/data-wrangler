import { chartTables, toCsv } from "./chart-data";

describe("chart data", () => {
  it("finds Altair's named datasets and inline values, once each", () => {
    const rows = [{ region: "South", sales: 1869.29 }];
    const spec = {
      datasets: { "data-abc": rows },
      data: { name: "data-abc" },
      layer: [{ mark: "rule", data: { values: [{ y: 1500 }] } }],
    };
    expect(chartTables(spec)).toEqual([
      { name: "data-abc", rows },
      { name: "data-2", rows: [{ y: 1500 }] },
    ]);
    expect(chartTables({ mark: "bar" })).toEqual([]);
  });

  it("writes CSV that spreadsheets open safely", () => {
    const csv = toCsv([
      { name: 'Acme, "Ltd"', note: "=HYPERLINK(1)", value: -3.5 },
      { name: "Line\nbreak", extra: null, value: { a: 1 } },
    ]);
    expect(csv.startsWith("\uFEFF")).toBe(true);
    expect(csv.slice(1).split("\r\n")).toEqual([
      "name,note,value,extra",
      `"Acme, ""Ltd""",'=HYPERLINK(1),-3.5,`,
      `"Line\nbreak",,"{""a"":1}",`,
      "",
    ]);
  });
});
