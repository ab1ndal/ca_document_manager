import { describe, it, expect } from "vitest";
import { viewReducer, initialViewState } from "../viewState.js";

const row = (id, extra = {}) => ({ id, decision: null, newState: null, ...extra });
const same = (a, b) => a === b;
const K = "a|nya:hot";

function loaded() {
  const s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "v" });
  return viewReducer(s, {
    type: "load/success",
    reqId: 1,
    data: { items: [row("a", { "nya:hot": "x", _internal: { "nya:hot": 1 } }), row("b")], review: [], rejected: [] },
  });
}
const opt = (s, value = "y") =>
  viewReducer(s, { type: "internal/optimistic", rfiId: "a", key: "nya:hot", value, base: { value: "x", version: 1 }, viewGen: s.viewGen });

describe("NYA cell edits", () => {
  it("optimistic keeps the edit beside the rows", () => {
    const s0 = loaded();
    const s = opt(s0);
    expect(s.edits[K]).toMatchObject({ value: "y", status: "saving" });
    expect(s.data).toBe(s0.data);
  });

  it("settled writes value and version into the row and drops the edit", () => {
    const s0 = loaded();
    const s = viewReducer(opt(s0), { type: "internal/settled", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen, result: { value: "y", version: 2, updatedBy: "Eleanor Siow" } });
    expect(s.edits).toEqual({});
    expect(s.data.items[0]["nya:hot"]).toBe("y");
    expect(s.data.items[0]._internal["nya:hot"]).toBe(2);
    expect(s.data.items[1]).toBe(s0.data.items[1]);
    expect(s.lastChange[K].updatedBy).toBe("Eleanor Siow");
  });

  it("settled to blank removes the key and keeps the version", () => {
    const s0 = loaded();
    const s = viewReducer(opt(s0, null), { type: "internal/settled", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen, result: { value: null, version: 3 } });
    expect("nya:hot" in s.data.items[0]).toBe(false);
    expect(s.data.items[0]._internal["nya:hot"]).toBe(3);
  });

  it("conflict puts their value in the row and keeps mine", () => {
    const s0 = loaded();
    const s = viewReducer(opt(s0), { type: "internal/conflict", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen, current: { value: "z", version: 5 } });
    expect(s.data.items[0]["nya:hot"]).toBe("z");
    expect(s.data.items[0]._internal["nya:hot"]).toBe(5);
    expect(s.edits[K]).toMatchObject({ value: "y", status: "conflict", theirs: { value: "z", version: 5 } });
  });

  it("archived column: row value and version untouched, edit kept with its reason", () => {
    const s0 = loaded();
    const s = viewReducer(opt(s0), { type: "internal/conflict", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen, current: null, reason: "column_archived" });
    expect(s.data).toBe(s0.data);
    expect(s.edits[K]).toMatchObject({ value: "y", status: "conflict", reason: "column_archived" });
  });

  it("a failed edit survives a silent reload and a decision", () => {
    const s0 = loaded();
    let s = viewReducer(opt(s0), { type: "internal/failed", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen, reason: "failed" });
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "v", silent: true });
    s = viewReducer(s, { type: "load/success", reqId: 2, data: s0.data, same });
    s = viewReducer(s, { type: "decide/settled", rfiId: "b", row: row("b"), bucket: "items", viewGen: s.viewGen });
    expect(s.edits[K]).toMatchObject({ value: "y", status: "failed" });
  });

  it("a reload showing my value drops the failed edit", () => {
    const s0 = loaded();
    let s = viewReducer(opt(s0), { type: "internal/failed", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen });
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "v", silent: true });
    s = viewReducer(s, { type: "load/success", reqId: 2, data: { items: [row("a", { "nya:hot": "y" }), row("b")], review: [], rejected: [] }, same });
    expect(s.edits).toEqual({});
  });

  it("a view switch clears edits and ignores the old view's answers", () => {
    const s0 = opt(loaded());
    const s = viewReducer(s0, { type: "load/start", reqId: 2, view: "w" });
    expect(s.edits).toEqual({});
    expect(viewReducer(s, { type: "internal/settled", rfiId: "a", key: "nya:hot", viewGen: s0.viewGen, result: {} })).toBe(s);
  });

  describe("attempt tags", () => {
    const tagged = (s, value, attempt) =>
      viewReducer(s, { type: "internal/optimistic", rfiId: "a", key: "nya:hot", value, attempt, base: { value: "x", version: 1 }, viewGen: s.viewGen });
    it("an older attempt's success lands in the row but keeps the newer edit", () => {
      const s0 = loaded();
      const s1 = tagged(tagged(s0, "old", 1), "new", 2);
      const s = viewReducer(s1, { type: "internal/settled", rfiId: "a", key: "nya:hot", attempt: 1, viewGen: s0.viewGen, result: { value: "old", version: 2 } });
      expect(s.edits[K]).toMatchObject({ value: "new", status: "saving", attempt: 2 });
      expect(s.data.items[0]._internal["nya:hot"]).toBe(2);
    });
    it("an older attempt's failure or conflict leaves the newer edit alone", () => {
      const s0 = loaded();
      const s1 = tagged(tagged(s0, "old", 1), "new", 2);
      const f = viewReducer(s1, { type: "internal/failed", rfiId: "a", key: "nya:hot", attempt: 1, viewGen: s0.viewGen, reason: "failed" });
      expect(f.edits[K]).toMatchObject({ value: "new", status: "saving" });
      const c = viewReducer(s1, { type: "internal/conflict", rfiId: "a", key: "nya:hot", attempt: 1, viewGen: s0.viewGen, current: { value: "z", version: 9 } });
      expect(c.edits[K]).toMatchObject({ value: "new", status: "saving" });
    });
  });
});
