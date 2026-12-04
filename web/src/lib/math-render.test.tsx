import { render, waitFor } from "@testing-library/react";

import { Markdown } from "@/components/Markdown";

describe("math in answers", () => {
  it("typesets formulas with KaTeX and leaves money alone", async () => {
    const { container } = render(
      <Markdown>
        {"Bartlett: $\\chi^2 = 161.13$ and \\(\\frac{a}{b}\\); premium **$32,120**.\n\n$$\ny = \\beta_0 + \\beta_1 x\n$$"}
      </Markdown>,
    );
    await waitFor(() => expect(container.querySelectorAll(".katex").length).toBe(3));
    expect(container.querySelectorAll(".katex-display")).toHaveLength(1);
    expect(container.textContent).toContain("$32,120");
    // The visible part has no raw LaTeX (the hidden MathML keeps the source as an annotation).
    const visible = Array.from(container.querySelectorAll(".katex-html"), (e) => e.textContent).join(" ");
    expect(visible).not.toContain("\\chi");
    expect(visible).toContain("χ");
    // KaTeX also writes MathML for screen readers.
    expect(container.querySelector("math")).not.toBeNull();
  });

  it("does not let LaTeX links through", async () => {
    const { container } = render(<Markdown>{"Click \\(\\href{javascript:alert(1)}{here}\\)"}</Markdown>);
    await waitFor(() => expect(container.querySelector(".katex, .katex-error")).not.toBeNull());
    expect(container.querySelector("a[href^='javascript']")).toBeNull();
  });
});
