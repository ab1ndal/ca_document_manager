import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { EMPTY_LOOKUPS, normalizeLookups, readCachedLookups, saveCachedLookups } from "../lookups.js";

function fakeStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, v),
    removeItem: (k) => m.delete(k),
    _m: m,
  };
}

describe("normalizeLookups", () => {
  it("fills missing parts with empty maps", () => {
    expect(normalizeLookups(null)).toEqual(EMPTY_LOOKUPS);
    expect(normalizeLookups({ people: { U1: "Ann" }, locations: [] })).toEqual({
      ...EMPTY_LOOKUPS,
      people: { U1: "Ann" },
    });
  });
});

describe("lookups cache", () => {
  let ls;
  beforeEach(() => {
    ls = fakeStorage();
    vi.stubGlobal("localStorage", ls);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips", () => {
    saveCachedLookups({ people: { U1: "Ann" }, locations: { l1: "L1" } });
    expect(readCachedLookups().people).toEqual({ U1: "Ann" });
    expect(readCachedLookups().locations).toEqual({ l1: "L1" });
  });
  it("is null when absent or corrupt", () => {
    expect(readCachedLookups()).toBeNull();
    ls.setItem("cadm:lookups", "{not json");
    expect(readCachedLookups()).toBeNull();
  });
  it("never throws when storage fails", () => {
    vi.stubGlobal("localStorage", {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("full"); },
    });
    expect(readCachedLookups()).toBeNull();
    expect(() => saveCachedLookups({ people: {} })).not.toThrow();
  });
});
