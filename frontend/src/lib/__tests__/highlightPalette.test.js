import { describe, it, expect } from "vitest";
import { PALETTE, contrastRatio, paletteEntry } from "../highlightPalette.js";

describe("highlight palette", () => {
  it("palette ids and names", () => {
    expect(PALETTE.map((p) => p.id)).toEqual(["red", "orange", "amber", "green", "teal", "blue", "purple", "gray"]);
    expect(PALETTE.map((p) => p.name)).toEqual(["Red", "Orange", "Amber", "Green", "Teal", "Blue", "Purple", "Gray"]);
  });

  it("every chip text is at least 7:1 on its background", () => {
    for (const p of PALETTE) expect(contrastRatio(p.chip.text, p.chip.bg)).toBeGreaterThanOrEqual(7);
  });

  it("every marker is at least 3:1 on white", () => {
    for (const p of PALETTE) expect(contrastRatio(p.marker, "#ffffff")).toBeGreaterThanOrEqual(3);
  });

  it("excel is FF plus the background hex, uppercase", () => {
    for (const p of PALETTE) expect(p.excel).toBe(`FF${p.chip.bg.slice(1).toUpperCase()}`);
    expect(paletteEntry("red").excel).toBe("FFFFE2E2");
  });

  it("unknown colour falls back to gray", () => {
    expect(paletteEntry("pink").id).toBe("gray");
    expect(paletteEntry(undefined).id).toBe("gray");
    expect(paletteEntry("teal").name).toBe("Teal");
  });

  it("contrast ratio extremes", () => {
    expect(contrastRatio("#000000", "#ffffff")).toBeCloseTo(21, 5);
    expect(contrastRatio("#ffffff", "#ffffff")).toBeCloseTo(1, 5);
  });
});
