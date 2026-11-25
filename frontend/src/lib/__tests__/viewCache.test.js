import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { saveView, loadView } from "../viewCache.js";

function fakeStorage() {
  const m = new Map();
  return {
    get length() { return m.size; },
    key: (i) => [...m.keys()][i] ?? null,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, v),
    removeItem: (k) => m.delete(k),
    _m: m,
  };
}

describe("viewCache", () => {
  let ls;
  beforeEach(() => {
    ls = fakeStorage();
    vi.stubGlobal("window", { localStorage: ls });
  });
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("round-trips", () => {
    saveView("INC 3", "abc", { items: [1] });
    expect(loadView("INC 3", "abc")).toEqual({ items: [1] });
    expect(ls._m.has("cadm:view:INC 3:abc")).toBe(true);
    expect(loadView("INC 3", "other")).toBeNull();
  });

  it("returns null when storage throws", () => {
    const boom = () => { throw new Error("x"); };
    vi.stubGlobal("window", {
      localStorage: { getItem: boom, setItem: boom, key: boom, get length() { return boom(); } },
    });
    expect(() => saveView("a", "", {})).not.toThrow();
    expect(loadView("a", "")).toBeNull();
  });

  it("evicts oldest beyond 10 entries", () => {
    let t = 1000;
    vi.spyOn(Date, "now").mockImplementation(() => t++);
    for (let i = 0; i < 12; i++) saveView("v" + i, "", { i });
    expect(ls._m.size).toBe(10);
    expect(loadView("v0", "")).toBeNull();
    expect(loadView("v1", "")).toBeNull();
    expect(loadView("v11", "")).toEqual({ i: 11 });
  });
});
