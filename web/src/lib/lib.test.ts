import { bellaFace, bellaHuman } from "@/lib/assets";
import { applyTheme } from "@/lib/theme";
import { cn } from "@/lib/utils";
import { blockingVegaLoader, isVegaLiteContentType, safeEmbedOptions } from "@/lib/vega";

describe("cn", () => {
  it("merges conflicting Tailwind utilities, last wins", () => {
    expect(cn("px-2 text-sm", false && "hidden", "px-4")).toBe("text-sm px-4");
  });
});

describe("isVegaLiteContentType", () => {
  it.each([
    ["application/vnd.vegalite.v5+json", true],
    ["application/vnd.vegalite.v6+json; charset=utf-8", true],
    ["Application/VND.VegaLite.v5+JSON", true],
    ["image/png", false],
    ["application/json", false],
    ["application/vnd.vegalite.v5", false],
    [null, false],
    [undefined, false],
  ])("%s -> %s", (contentType, expected) => {
    expect(isVegaLiteContentType(contentType)).toBe(expected);
  });
});

describe("safe Vega embedding", () => {
  it("refuses every load", async () => {
    await expect(blockingVegaLoader.load("https://evil.example/data.csv")).rejects.toThrow();
    await expect(blockingVegaLoader.http("https://evil.example", {})).rejects.toThrow();
    await expect(blockingVegaLoader.file("/etc/passwd")).rejects.toThrow();
  });

  it("uses the AST interpreter and the blocking loader", () => {
    const options = safeEmbedOptions("light");
    expect(options.ast).toBe(true);
    expect(options.expr).toBeDefined();
    expect(options.loader).toBe(blockingVegaLoader);
    expect(options.actions).toBe(false);
  });
});

describe("theme", () => {
  it("toggles the .dark class on <html>", () => {
    applyTheme("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    applyTheme("light");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });
});

describe("mascot assets", () => {
  it("exposes AVIF and WebP srcsets", () => {
    // The face is a 500 px crop and is never shown above 120 px, so 160 and 320 suffice.
    for (const [mascot, widest] of [
      [bellaHuman, 960],
      [bellaFace, 320],
    ] as const) {
      expect(mascot.avif.split(", ").length).toBeGreaterThanOrEqual(2);
      expect(mascot.webp).toMatch(new RegExp(` ${widest}w$`));
      expect(mascot.fallback).toBeTruthy();
    }
  });
});
