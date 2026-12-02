import { render } from "@testing-library/react";

import { Markdown } from "../components/Markdown";
import { formatBytes } from "../pages/DatasetsPage";

describe("Markdown", () => {
  it("renders GFM tables", () => {
    const { container } = render(<Markdown>{"| a | b |\n|---|---|\n| 1 | 2 |"}</Markdown>);
    expect(container.querySelector("table td")?.textContent).toBe("1");
  });

  it("never renders raw HTML or javascript: links from model output", () => {
    const { container } = render(
      <Markdown>{'<script>alert(1)</script><img src=x onerror="alert(1)"> [click](javascript:alert(1))'}</Markdown>,
    );
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    const link = container.querySelector("a");
    expect(link?.getAttribute("href") ?? "").not.toContain("javascript:");
  });
});

describe("formatBytes", () => {
  it.each([
    [512, "512 B"],
    [2048, "2.0 KB"],
    [5 * 1024 * 1024, "5.0 MB"],
    [1.5 * 1024 ** 3, "1.5 GB"],
    [4096 * 1024 ** 3, "4096.0 GB"],
  ])("%d -> %s", (bytes, expected) => {
    expect(formatBytes(bytes)).toBe(expected);
  });
});
