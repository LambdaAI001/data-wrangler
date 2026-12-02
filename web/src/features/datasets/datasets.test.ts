import {
  dtypeMeta,
  fileKind,
  formatBytes,
  formatCell,
  formatCount,
  formatShare,
  relativeTime,
  statusMeta,
  summarizeProfile,
  uploadProblem,
} from "./format";

describe("formatBytes / formatCount", () => {
  it("formats sizes and counts", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(1536)).toBe("1.5 KB");
    expect(formatBytes(5 * 1024 ** 3)).toBe("5.0 GB");
    expect(formatCount(null)).toBe("–");
    expect(formatCount(1234)).toBe((1234).toLocaleString());
  });
});

describe("fileKind", () => {
  it("picks the kind from the extension, or Database for imports", () => {
    expect(fileKind({ connection_id: null, original_filename: "claims.CSV" }).label).toBe("CSV");
    expect(fileKind({ connection_id: null, original_filename: "book.xlsx" }).label).toBe("Excel");
    expect(fileKind({ connection_id: null, original_filename: "x.parquet" }).label).toBe("Parquet");
    expect(fileKind({ connection_id: null, original_filename: "notes" }).label).toBe("File");
    expect(fileKind({ connection_id: "c1", original_filename: "query.parquet" }).label).toBe("Database");
  });
});

describe("uploadProblem", () => {
  it("accepts supported files and rejects the rest", () => {
    expect(uploadProblem({ name: "a.csv", size: 10 })).toBeNull();
    expect(uploadProblem({ name: "A.XLSX", size: 10 })).toBeNull();
    expect(uploadProblem({ name: "a.txt", size: 10 })).toMatch(/CSV, Excel/);
    expect(uploadProblem({ name: "a.csv", size: 0 })).toMatch(/empty/);
    expect(uploadProblem({ name: "a.csv", size: 1024 ** 3 + 1 })).toMatch(/1 GB/);
  });
});

describe("dtypeMeta", () => {
  it.each([
    ["int64", "Number"],
    ["Float64", "Number"],
    ["uint8", "Number"],
    ["bool", "Boolean"],
    ["boolean", "Boolean"],
    ["datetime64[ns, UTC]", "Date/time"],
    ["timedelta64[ns]", "Duration"],
    ["category", "Category"],
    ["object", "Text"],
    ["string", "Text"],
  ])("%s is %s", (dtype, label) => {
    expect(dtypeMeta(dtype).label).toBe(label);
  });
});

describe("profile summary", () => {
  it("adds up missing values across columns", () => {
    const summary = summarizeProfile(10, [
      { name: "a", dtype: "int64", null_count: 2, unique_count: 8 },
      { name: "b", dtype: "object", null_count: 0, unique_count: 3 },
    ]);
    expect(summary).toEqual({ missing: 2, cells: 20, missingShare: 0.1, columnsWithMissing: 1 });
    expect(summarizeProfile(0, []).missingShare).toBe(0);
  });

  it("formats shares", () => {
    expect(formatShare(0)).toBe("0%");
    expect(formatShare(0.0004)).toBe("<0.1%");
    expect(formatShare(0.05)).toBe("5.0%");
    expect(formatShare(0.5)).toBe("50%");
  });
});

describe("status and cells", () => {
  it("labels statuses and marks busy ones", () => {
    expect(statusMeta("ready")).toMatchObject({ label: "Ready", busy: false });
    expect(statusMeta("processing").busy).toBe(true);
    expect(statusMeta("uploaded").label).toBe("Queued");
    expect(statusMeta("failed").label).toBe("Failed");
  });

  it("formats sample cells", () => {
    expect(formatCell(null)).toBe("");
    expect(formatCell(3.5)).toBe("3.5");
    expect(formatCell({ a: 1 })).toBe('{"a":1}');
    expect(formatCell("2024-01-01T00:00:00.000")).toBe("2024-01-01");
    expect(formatCell("2024-01-01T09:30:00")).toBe("2024-01-01T09:30:00");
  });

  it("describes times relative to now", () => {
    const now = Date.parse("2026-12-02T12:00:00Z");
    expect(relativeTime("2026-12-02T11:59:30Z", now)).toBe("just now");
    expect(relativeTime("2026-12-02T09:00:00Z", now)).toMatch(/3 hours ago/);
  });
});
