import { describe, it, expect } from "vitest";
import { pickFocusTarget } from "../focus.js";

const el = (name, isConnected = true) => ({ name, isConnected, focus() {} });

describe("pickFocusTarget", () => {
  it("the element that opened the dialog while it is still on the page", () => {
    const opener = el("opener");
    expect(pickFocusTarget(opener, () => [el("fallback")])).toBe(opener);
  });
  it("first connected fallback when the opener is gone (row moved after a decision)", () => {
    const fb = el("review heading");
    expect(pickFocusTarget(el("opener", false), () => [null, el("cell", false), fb])).toBe(fb);
    expect(pickFocusTarget(null, () => [fb])).toBe(fb);
  });
  it("nothing usable -> null (the browser default applies)", () => {
    expect(pickFocusTarget(el("opener", false), () => [null, { isConnected: true }])).toBeNull();
    expect(pickFocusTarget(null)).toBeNull();
  });
});
