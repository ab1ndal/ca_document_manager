import { describe, it, expect } from "vitest";
import { viewReducer, initialViewState } from "../viewState.js";
import { classifySaveError, isRetryable, leavePending, openProblems, rowsWithEdits } from "../internalEditing.js";

const KEY = "nya:hot";
const row = (id, extra = {}) => ({ id, decision: null, newState: null, ...extra });
const same = (a, b) => a === b;

function loaded(view = "v") {
  const s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view });
  return viewReducer(s, {
    type: "load/success",
    reqId: 1,
    data: {
      items: [row("a", { [KEY]: "x", _internal: { [KEY]: 3 } }), row("b")],
      review: [row("c", { [KEY]: "long", _internal: { [KEY]: 1 }, _internalTrunc: [KEY] })],
      rejected: [],
      internalStamp: "s1",
    },
  });
}
const cell = (extra = {}) => ({ itemId: "a", key: KEY, columnId: "hot", value: "theirs", version: 4, updatedAt: "2026-12-06T10:00:00Z", updatedBy: "Maria Lopez", trunc: false, ...extra });
const live = (s, extra = {}, at = 1000) => viewReducer(s, { type: "live/cell", ...cell(extra), at });
const rowOf = (s, id) => ["items", "review", "rejected"].flatMap((b) => s.data[b]).find((r) => r.id === id);

describe("answers older than a live value", () => {
  const settle = (s, version, value = "mine", attempt = 1) =>
    viewReducer(s, { type: "internal/settled", rfiId: "a", key: KEY, attempt, viewGen: s.viewGen, result: { value, version } });

  it("a late save answer never replaces a newer live value; the edit still settles", () => {
    let s = loaded();
    s = viewReducer(s, { type: "internal/optimistic", rfiId: "a", key: KEY, value: "mine", viewGen: s.viewGen, attempt: 1, base: { value: "x", version: 3 } });
    s = live(s, { version: 5, value: "theirs" });
    s = settle(s, 4);
    expect(rowOf(s, "a")[KEY]).toBe("theirs");
    expect(rowOf(s, "a")._internal[KEY]).toBe(5);
    expect(s.edits[`a|${KEY}`]).toBeUndefined();
  });

  it("a conflict answer older than the live value keeps the live value", () => {
    let s = loaded();
    s = viewReducer(s, { type: "internal/optimistic", rfiId: "a", key: KEY, value: "mine", viewGen: s.viewGen, attempt: 1, base: { value: "x", version: 3 } });
    s = live(s, { version: 6, value: "newest" });
    s = viewReducer(s, { type: "internal/conflict", rfiId: "a", key: KEY, viewGen: s.viewGen, attempt: 1, current: { value: "older", version: 4 } });
    expect(rowOf(s, "a")[KEY]).toBe("newest");
    expect(s.edits[`a|${KEY}`].status).toBe("conflict");
  });

  it("the full text of the same version replaces a cut preview; an older full text does not", () => {
    let s = loaded();
    s = viewReducer(s, { type: "internal/full", rfiId: "c", key: KEY, viewGen: s.viewGen, value: "long text in full", version: 1 });
    expect(rowOf(s, "c")[KEY]).toBe("long text in full");
    expect(rowOf(s, "c")._internalTrunc).toEqual([]);
    s = viewReducer(s, { type: "internal/full", rfiId: "a", key: KEY, viewGen: s.viewGen, value: "stale", version: 2 });
    expect(rowOf(s, "a")[KEY]).toBe("x");
  });
});

describe("live/cell", () => {
  it("a newer version lands in the row with its time, name and flash", () => {
    const s0 = loaded();
    const s = live(s0);
    expect(rowOf(s, "a")[KEY]).toBe("theirs");
    expect(rowOf(s, "a")._internal[KEY]).toBe(4);
    expect(s.lastChange[`a|${KEY}`]).toEqual({ updatedAt: "2026-12-06T10:00:00Z", updatedBy: "Maria Lopez" });
    expect(s.flash[`a|${KEY}`]).toBe(1000);
    expect(rowOf(s, "b")).toBe(rowOf(s0, "b"));
    expect(s.data.review).toBe(s0.data.review);
  });

  it("an equal or older version is ignored", () => {
    const s0 = loaded();
    expect(live(s0, { version: 3 })).toBe(s0);
    expect(live(s0, { version: 2 })).toBe(s0);
  });

  it("a cell of a row not in this list changes nothing", () => {
    const s0 = loaded();
    expect(live(s0, { itemId: "zzz" })).toBe(s0);
  });

  it("a blank value removes the key and keeps the version", () => {
    const s = live(loaded(), { value: null });
    expect(KEY in rowOf(s, "a")).toBe(false);
    expect(rowOf(s, "a")._internal[KEY]).toBe(4);
  });

  it("the trunc flag is set and cleared", () => {
    let s = live(loaded(), { itemId: "a", trunc: true });
    expect(rowOf(s, "a")._internalTrunc).toEqual([KEY]);
    s = live(s, { itemId: "c", version: 2, trunc: false, value: "short" });
    expect(rowOf(s, "c")._internalTrunc).toEqual([]);
    s = live(s, { itemId: "a", version: 5, trunc: true });
    expect(rowOf(s, "a")._internalTrunc).toEqual([KEY]);
  });

  it("a pending saving edit is untouched and still shows mine", () => {
    const s0 = loaded();
    const s1 = viewReducer(s0, { type: "internal/optimistic", rfiId: "a", key: KEY, value: "mine", base: { value: "x", version: 3 }, viewGen: s0.viewGen, attempt: 1 });
    const s = live(s1);
    expect(s.edits).toBe(s1.edits);
    expect(rowOf(s, "a")._internal[KEY]).toBe(4); // a later conflict compares against theirs
    const shown = rowsWithEdits(s.data.items, s.edits);
    expect(shown[0][KEY]).toBe("mine");
    expect(shown[0]._editState[KEY]).toBe("saving");
  });

  it("live/cells applies a batch in one pass", () => {
    const s = viewReducer(loaded(), {
      type: "live/cells",
      cells: [cell(), cell({ itemId: "c", version: 9, value: "new", trunc: true }), cell({ itemId: "b", version: 1, value: "b1" })],
      at: 5,
    });
    expect(rowOf(s, "a")[KEY]).toBe("theirs");
    expect(rowOf(s, "c")[KEY]).toBe("new");
    expect(rowOf(s, "b")[KEY]).toBe("b1");
    expect(Object.keys(s.flash).sort()).toEqual([`a|${KEY}`, `b|${KEY}`, `c|${KEY}`]);
  });

  it("a cell for another view is ignored", () => {
    const s0 = loaded();
    expect(viewReducer(s0, { type: "live/cell", ...cell(), view: "other" })).toBe(s0);
  });

  it("flash/expire drops one mark; a view change clears them all", () => {
    let s = live(loaded());
    s = live(s, { itemId: "c", version: 2 });
    s = viewReducer(s, { type: "flash/expire", k: `a|${KEY}` });
    expect(Object.keys(s.flash)).toEqual([`c|${KEY}`]);
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "other" });
    expect(s.flash).toEqual({});
  });
});

describe("live cells during a rows load", () => {
  it("a buffered newer value survives the older snapshot; an older one does not win", () => {
    const s0 = loaded();
    let s = viewReducer(s0, { type: "load/start", reqId: 2, view: "v", silent: true });
    s = live(s, { version: 5, value: "during" });
    expect(rowOf(s, "a")[KEY]).toBe("during"); // applied to what is on screen at once
    s = live(s, { itemId: "c", version: 2, value: "c-old" });
    s = viewReducer(s, {
      type: "load/success",
      reqId: 2,
      data: {
        items: [row("a", { [KEY]: "snapshot", _internal: { [KEY]: 4 } })],
        review: [row("c", { [KEY]: "c-new", _internal: { [KEY]: 3 } })],
        rejected: [],
      },
    });
    expect(rowOf(s, "a")[KEY]).toBe("during");
    expect(rowOf(s, "a")._internal[KEY]).toBe(5);
    expect(rowOf(s, "c")[KEY]).toBe("c-new");
    expect(s.liveBuffer).toEqual([]);
  });

  it("the buffer applies to a first load too (no data yet) and is cleared by a failure", () => {
    let s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "v" });
    s = live(s, { version: 7, value: "early" });
    expect(s.liveBuffer).toHaveLength(1);
    const ok = viewReducer(s, {
      type: "load/success",
      reqId: 1,
      data: { items: [row("a", { [KEY]: "x", _internal: { [KEY]: 6 } })], review: [], rejected: [] },
    });
    expect(rowOf(ok, "a")[KEY]).toBe("early");
    const failed = viewReducer(s, { type: "load/failure", reqId: 1, error: new Error("x") });
    expect(failed.liveBuffer).toEqual([]);
  });

  it("an answer for an older request keeps the buffer", () => {
    let s = viewReducer(loaded(), { type: "load/start", reqId: 2, view: "v", silent: true });
    s = live(s, { version: 5 });
    const stale = viewReducer(s, { type: "load/success", reqId: 1, data: { items: [], review: [], rejected: [] } });
    expect(stale).toBe(s);
  });

  it("without a load in flight nothing is buffered", () => {
    expect(live(loaded()).liveBuffer).toEqual([]);
  });
});

describe("live/stamp and internal/held", () => {
  it("live/stamp adopts the stamp without a reload", () => {
    const s0 = loaded();
    const s = viewReducer(s0, { type: "live/stamp", stamp: "s2" });
    expect(s.data.internalStamp).toBe("s2");
    expect(s.loading).toBe(false);
    expect(s.reqId).toBe(s0.reqId);
    expect(s.data.items).toBe(s0.data.items);
  });

  it("internal/held keeps the typed text with its reason and the base of the edit", () => {
    const s0 = loaded();
    const s1 = viewReducer(s0, { type: "internal/optimistic", rfiId: "a", key: KEY, value: "mine", base: { value: "x", version: 3 }, viewGen: s0.viewGen, attempt: 1 });
    const s = viewReducer(s1, { type: "internal/held", rfiId: "a", key: KEY, value: "mine 2", reason: "locked", by: "Maria Lopez", byYou: false, viewGen: s0.viewGen });
    expect(s.edits[`a|${KEY}`]).toMatchObject({ rfiId: "a", key: KEY, value: "mine 2", status: "held", reason: "locked", by: "Maria Lopez", byYou: false, base: { value: "x", version: 3 } });
    const fresh = viewReducer(s0, { type: "internal/held", rfiId: "a", key: KEY, value: "t", reason: "taken_over", by: "Alex Chen", byYou: true, viewGen: s0.viewGen });
    expect(fresh.edits[`a|${KEY}`]).toMatchObject({ status: "held", reason: "taken_over", byYou: true, base: { value: "x", version: 3 } });
    expect(viewReducer(s0, { type: "internal/held", rfiId: "a", key: KEY, value: "t", reason: "gone", viewGen: s0.viewGen + 1 })).toBe(s0);
  });

  it("a held edit whose value the server now holds is dropped by a reload", () => {
    const s0 = loaded();
    const s1 = viewReducer(s0, { type: "internal/held", rfiId: "a", key: KEY, value: "theirs", reason: "locked", by: "M", viewGen: s0.viewGen });
    const s2 = viewReducer(s1, { type: "load/start", reqId: 2, view: "v", silent: true });
    const s = viewReducer(s2, {
      type: "load/success",
      reqId: 2,
      same,
      data: { items: [row("a", { [KEY]: "theirs", _internal: { [KEY]: 4 } })], review: [], rejected: [] },
    });
    expect(s.edits).toEqual({});
  });
});

describe("held edits count as open problems", () => {
  const edits = {
    a: { rfiId: "r1", key: KEY, status: "held", reason: "locked" },
    b: { rfiId: "r2", key: KEY, status: "failed" },
    c: { rfiId: "r3", key: KEY, status: "conflict" },
    d: { rfiId: "r4", key: KEY, status: "saving" },
  };

  it("openProblems counts held with failed and conflict", () => {
    expect(openProblems(edits).map((e) => e.rfiId)).toEqual(["r1", "r2", "r3"]);
  });

  it("held joins failed where Retry applies", () => {
    expect(isRetryable("held")).toBe(true);
    expect(isRetryable("failed")).toBe(true);
    expect(isRetryable("conflict")).toBe(false);
    expect(isRetryable("saving")).toBe(false);
    expect(isRetryable(undefined)).toBe(false);
  });

  it("the leave prompt lists a held edit and offers Retry", () => {
    const p = leavePending(openProblems({ a: edits.a }), "INC 4");
    expect(p).toMatchObject({ count: 1, failed: true, target: "INC 4" });
    expect(p.problems.map((e) => e.rfiId)).toEqual(["r1"]);
  });

  it("a 423 on save is kind locked, naming the holder", () => {
    const col = { name: "Hot" };
    const r = { customIdentifier: "05221" };
    expect(classifySaveError({ status: 423, body: { error: "locked", name: "Maria Lopez" } }, col, r)).toEqual({
      kind: "locked",
      toast: "Maria Lopez started editing first. Your text is kept: Retry when they finish.",
    });
    expect(classifySaveError({ status: 423, body: { error: "locked" } }, col, r).toast).toMatch(/^A teammate started editing first/);
  });
});
