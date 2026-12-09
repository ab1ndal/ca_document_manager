import { describe, it, expect } from "vitest";
import { helpDescription, helpSummary, inlineParts, parseGuide } from "../viewsHelp.js";
import { kindUi } from "../itemKinds.js";
import guideText from "../../../../docs/guides/views.md?raw";

describe("help summary", () => {
  it("is short, plain and never says increment", () => {
    const text = helpSummary(kindUi("rfi")).join(" ");
    const words = text.split(/\s+/).length;
    expect(words).toBeGreaterThan(100);
    expect(words).toBeLessThan(200);
    expect(text).not.toMatch(/increment/i);
    expect(text).toMatch(/Table columns/);
    expect(text).toMatch(/^A view lists RFIs NYA took part in\./);
  });
  it("speaks the page's kind", () => {
    expect(helpDescription(kindUi("submittal"))).toBe("What decides which submittals a view lists.");
    expect(helpSummary(kindUi("submittal")).join(" ")).not.toMatch(/\bRFIs?\b/);
  });
});

describe("parseGuide", () => {
  it("reads headings, paragraphs, lists with nesting and continuation lines, and tables", () => {
    const md = [
      "# Title",
      "",
      "First line",
      "second line.",
      "",
      "1. **One** item",
      "   goes on here.",
      "2. Two",
      "   - nested a",
      "     more",
      "",
      "| A | B |",
      "|---|---|",
      "| x | |",
      "",
      "- bullet",
    ].join("\r\n");
    expect(parseGuide(md)).toEqual([
      { type: "heading", level: 1, text: "Title" },
      { type: "paragraph", text: "First line second line." },
      { type: "list", ordered: true, items: [
        { text: "**One** item goes on here.", children: [] },
        { text: "Two", children: ["nested a more"] },
      ] },
      { type: "table", head: ["A", "B"], rows: [["x", ""]] },
      { type: "list", ordered: false, items: [{ text: "bullet", children: [] }] },
    ]);
  });

  it("reads the real guide: its sections and tables, no stray Markdown in the text", () => {
    const blocks = parseGuide(guideText);
    const headings = blocks.filter((b) => b.type === "heading").map((b) => b.text);
    expect(headings[0]).toBe("How views work");
    expect(headings).toContain("The three groups");
    expect(blocks.some((b) => b.type === "table")).toBe(true);
    for (const b of blocks.filter((x) => x.type === "paragraph")) {
      expect(b.text).not.toMatch(/^\s*(#|\||- )/);
    }
  });
});

describe("inlineParts", () => {
  it("splits bold, italic and code", () => {
    expect(inlineParts("a **b** *c* `d` e")).toEqual([
      { text: "a " }, { text: "b", strong: true }, { text: " " }, { text: "c", em: true },
      { text: " " }, { text: "d", code: true }, { text: " e" },
    ]);
    expect(inlineParts("plain")).toEqual([{ text: "plain" }]);
  });
});
