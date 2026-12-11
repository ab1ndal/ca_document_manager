// @vitest-environment jsdom
// Header width is measured in the font the header really renders in (review 2026-12-11).
import { describe, it, expect, afterEach, vi } from "vitest";
import { HEADER_FONT, headerFontOf, headerTextMeasure } from "../gridDefaults.js";

afterEach(() => {
  vi.unstubAllGlobals();
});

function stubCanvas() {
  const fonts = [];
  class FakeCanvas {
    getContext() {
      const ctx = {
        set font(f) {
          fonts.push(f);
          this._f = f;
        },
        get font() {
          return this._f;
        },
        measureText: (t) => ({ width: t.length * (ctx._f.includes("Wide") ? 20 : 10) }),
      };
      return ctx;
    }
  }
  vi.stubGlobal("OffscreenCanvas", FakeCanvas);
  return fonts;
}

describe("header font", () => {
  it("reads the font a header element renders in", () => {
    const el = document.createElement("span");
    el.style.font = "italic 600 13px Manrope, sans-serif";
    document.body.appendChild(el);
    const font = headerFontOf(el);
    expect(font).toContain("600");
    expect(font).toContain("13px");
    expect(font).toContain("Manrope");
    el.remove();
  });

  it("measures with the given font (one measurer per font); the default font is the app's (Manrope)", () => {
    const fonts = stubCanvas();
    expect(HEADER_FONT).toContain("Manrope");
    const wide = headerTextMeasure('500 14px "Wide Test"');
    expect(fonts.at(-1)).toBe('500 14px "Wide Test"');
    expect(wide("abcd")).toBe(80);
    const narrow = headerTextMeasure('500 14px "Narrow Test"');
    expect(narrow("abcd")).toBe(40);
    expect(headerTextMeasure('500 14px "Wide Test"')).toBe(wide);
  });
});
