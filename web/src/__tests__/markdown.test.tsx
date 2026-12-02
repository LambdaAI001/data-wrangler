import { render } from "@testing-library/react";

import { Markdown } from "../components/Markdown";
import { formatBytes } from "../pages/DatasetsPage";

describe("Markdown (Streamdown with the safe settings)", () => {
  it("renders GFM tables", async () => {
    const { findByText, container } = render(<Markdown>{"| a | b |\n|---|---|\n| 1 | 2 |\n\nend"}</Markdown>);
    await findByText("end");
    expect(container.querySelector("table td")?.textContent).toBe("1");
  });

  it("never renders raw HTML, images or javascript: links from model output", async () => {
    const { container, findByText } = render(
      <Markdown>
        {'<script>alert(1)</script><img src=x onerror="alert(1)">\n\n' +
          "<iframe src=\"https://evil.example\"></iframe>\n\n" +
          "![x](https://evil.example/p.png)\n\n" +
          "[click](javascript:alert(1)) [data](data:text/html,<b>x</b>) [ok](https://britam.com) end"}
      </Markdown>,
    );
    await findByText(/end/);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("[onerror]")).toBeNull();
    const hrefs = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href") ?? "");
    expect(hrefs.some((href) => /^(javascript|data):/i.test(href))).toBe(false);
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
