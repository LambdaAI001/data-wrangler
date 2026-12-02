import { render } from "@testing-library/react";

import { MessageResponse } from "@/components/ai-elements/message";

describe("MessageResponse (Streamdown with safeStreamdownProps)", () => {
  it("renders GFM markdown", async () => {
    const { findByText } = render(<MessageResponse>{"**bold** and `code`"}</MessageResponse>);
    expect((await findByText("bold")).getAttribute("data-streamdown")).toBe("strong");
  });

  it("never renders raw HTML, remote images or javascript: links", async () => {
    const { container, findByText } = render(
      <MessageResponse>
        {
          '<script>alert(1)</script><img src=x onerror="alert(1)">\n\n' +
            "![tracker](https://evil.example/p.png?d=secret)\n\n" +
            "[click](javascript:alert(1)) and [ok](https://britam.com) end"
        }
      </MessageResponse>,
    );
    await findByText(/end/);
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    const hrefs = [...container.querySelectorAll("a")].map((a) => a.getAttribute("href") ?? "");
    expect(hrefs.some((href) => href.includes("javascript:"))).toBe(false);
  });

  it("ignores caller attempts to re-enable raw HTML", async () => {
    const { container, findByText } = render(
      <MessageResponse skipHtml={false} rehypePlugins={[]}>
        {"<b id='raw'>raw</b> done"}
      </MessageResponse>,
    );
    await findByText(/done/);
    expect(container.querySelector("#raw")).toBeNull();
  });
});
