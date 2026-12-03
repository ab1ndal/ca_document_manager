import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { clearAllCaches, readView, saveView } from "../viewCache.js";

function fakeStorage() {
  const m = new Map();
  return {
    get length() { return m.size; },
    key: (i) => [...m.keys()][i] ?? null,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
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

  it("round-trips under a project-keyed name", () => {
    saveView("p1", "INC 3", "abc", { items: [1] });
    expect(readView("p1", "INC 3", "abc")).toEqual({ items: [1] });
    expect(ls._m.has("cadm:p1:view:INC 3:abc")).toBe(true);
    expect(readView("p1", "INC 3", "other")).toBeNull();
  });

  it("keys by group: default and other groups never share an entry", () => {
    saveView("p1", "inc-1", "", { items: ["with"] });
    saveView("p1", "inc-1", "", { items: ["closed"] }, "closed");
    expect(readView("p1", "inc-1", "")).toEqual({ items: ["with"] });
    expect(readView("p1", "inc-1", "", "with_nya")).toEqual({ items: ["with"] });
    expect(readView("p1", "inc-1", "", "closed")).toEqual({ items: ["closed"] });
    expect(readView("p1", "inc-1", "", "all")).toBeNull();
  });

  it("isolates projects: project A's entry is not readable as B", () => {
    saveView("A", "INC 3", "", { items: ["a"] });
    expect(readView("B", "INC 3", "")).toBeNull();
    saveView("B", "INC 3", "", { items: ["b"] });
    expect(readView("A", "INC 3", "")).toEqual({ items: ["a"] });
    expect(readView("B", "INC 3", "")).toEqual({ items: ["b"] });
  });

  it("returns null when storage throws", () => {
    const boom = () => { throw new Error("x"); };
    vi.stubGlobal("window", {
      localStorage: { getItem: boom, setItem: boom, key: boom, get length() { return boom(); } },
    });
    expect(() => saveView("p", "a", "", {})).not.toThrow();
    expect(readView("p", "a", "")).toBeNull();
    expect(() => clearAllCaches()).not.toThrow();
  });

  it("evicts the oldest view entries beyond 10, leaving other caches alone", () => {
    ls.setItem("cadm:p:lookups", "{}");
    let t = 1000;
    vi.spyOn(Date, "now").mockImplementation(() => t++);
    for (let i = 0; i < 12; i++) saveView(i % 2 ? "p" : "q", "v" + i, "", { i });
    expect([...ls._m.keys()].filter((k) => k.includes(":view:"))).toHaveLength(10);
    expect(readView("q", "v0", "")).toBeNull();
    expect(readView("p", "v1", "")).toBeNull();
    expect(readView("p", "v11", "")).toEqual({ i: 11 });
    expect(ls._m.has("cadm:p:lookups")).toBe(true);
  });

  it("clearAllCaches removes every cadm: key and nothing else", () => {
    saveView("p", "INC 1", "", {});
    ls.setItem("cadm:p:lookups", "{}");
    ls.setItem("cadm:lastProject", "p");
    ls.setItem("cadm:view:legacy:", "{}");
    ls.setItem("msal.token", "keep");
    clearAllCaches();
    expect([...ls._m.keys()]).toEqual(["msal.token"]);
  });
});
