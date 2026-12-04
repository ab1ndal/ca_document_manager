import { describe, it, expect } from "vitest";
import { viewReducer, initialViewState } from "../viewState.js";

const row = (id, extra = {}) => ({ id, decision: null, decisionStale: false, newState: null, ...extra });
const data = () => ({
  generatedAt: "2026-03-10T00:00:00Z",
  items: [
    row("a", { newState: "new" }),
    row("b", { newState: "updated" }),
  ],
  review: [row("c")],
  rejected: [],
  counts: { items: 2, review: 1, rejected: 0, new: 1, updated: 1 },
});
const loaded = () => {
  const s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "INC 1" });
  return viewReducer(s, { type: "load/success", reqId: 1, data: data() });
};

describe("viewReducer", () => {
  it("ignores stale reqId on success", () => {
    let s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "INC 1" });
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "INC 1" });
    expect(viewReducer(s, { type: "load/success", reqId: 1, data: data() }).data).toBeNull();
    expect(viewReducer(s, { type: "load/success", reqId: 2, data: data() }).data).not.toBeNull();
  });

  it("a group switch (reset) on the same view starts fresh: no old group's rows, new viewGen", () => {
    const s = loaded();
    const r = viewReducer(s, { type: "load/start", reqId: 2, view: "INC 1", reset: true });
    expect(r.data).toBeNull();
    expect(r.loading).toBe(true);
    expect(r.viewGen).toBe(s.viewGen + 1);
    expect(r.pending).toEqual({});
    // a decision settling from the previous group's list does not land in the new one
    const after = viewReducer({ ...r, data: data() }, { type: "decide/settled", rfiId: "a", row: null, bucket: null, viewGen: s.viewGen });
    expect(after.data.items.map((x) => x.id)).toEqual(["a", "b"]);
  });

  it("clears data when view changes, keeps otherwise", () => {
    const s = loaded();
    expect(viewReducer(s, { type: "load/start", reqId: 2, view: "INC 1" }).data).not.toBeNull();
    const c = viewReducer(s, { type: "load/start", reqId: 2, view: "INC 2" });
    expect(c.data).toBeNull();
    expect(c.viewGen).toBe(s.viewGen + 1);
  });

  it("optimistic then settled moves the row", () => {
    let s = loaded();
    const g = s.viewGen;
    s = viewReducer(s, { type: "decide/optimistic", rfiId: "c", decision: "rejected", viewGen: g });
    expect(s.data.review[0].decision).toBe("rejected");
    s = viewReducer(s, {
      type: "decide/settled",
      row: row("c", { decision: "rejected", decisionVersion: 1 }),
      bucket: "rejected",
      viewGen: g,
    });
    expect(s.data.review).toHaveLength(0);
    expect(s.data.rejected.map((r) => r.id)).toEqual(["c"]);
    expect(s.data.counts.rejected).toBe(1);
    expect(s.data.counts.review).toBe(0);
  });

  it("failed rolls back to snapshot", () => {
    let s = loaded();
    const snapshot = s.data;
    s = viewReducer(s, { type: "decide/optimistic", rfiId: "a", decision: "accepted", viewGen: s.viewGen });
    s = viewReducer(s, { type: "decide/failed", snapshot, viewGen: s.viewGen });
    expect(s.data).toBe(snapshot);
  });

  it("ignores decide actions from an old viewGen", () => {
    let s = loaded();
    const old = s.viewGen;
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "INC 2" });
    s = viewReducer(s, { type: "load/success", reqId: 2, data: data() });
    const before = s.data;
    expect(viewReducer(s, { type: "decide/settled", row: row("c"), bucket: "rejected", viewGen: old }).data).toBe(before);
    expect(viewReducer(s, { type: "decide/optimistic", rfiId: "c", decision: "accepted", viewGen: old }).data).toBe(before);
    expect(viewReducer(s, { type: "decide/failed", snapshot: null, viewGen: old }).data).toBe(before);
  });

  it("seen clears all newState when cutoff >= generatedAt", () => {
    let s = loaded();
    s = viewReducer(s, { type: "seen/success", cutoff: "2026-03-10T00:00:00Z" });
    expect(s.data.items.every((r) => r.newState === null)).toBe(true);
    expect(s.data.counts.new).toBe(0);
    expect(s.data.counts.updated).toBe(0);
  });

  it("seen changes nothing when cutoff is older than generatedAt", () => {
    const s = loaded();
    const after = viewReducer(s, { type: "seen/success", cutoff: "2026-03-09T00:00:00Z" });
    expect(after).toBe(s);
    expect(after.data.items[0].newState).toBe("new");
  });

  it("settled with row null removes the row from all buckets", () => {
    let s = loaded();
    const g = s.viewGen;
    s = viewReducer(s, { type: "decide/optimistic", rfiId: "c", decision: "accepted", bucket: "items", viewGen: g });
    expect(s.data.items.map((r) => r.id)).toContain("c");
    s = viewReducer(s, { type: "decide/settled", rfiId: "c", row: null, bucket: null, viewGen: g });
    for (const b of ["items", "review", "rejected"]) {
      expect(s.data[b].map((r) => r.id)).not.toContain("c");
    }
    expect(s.data.counts.items).toBe(2);
    expect(s.data.counts.review).toBe(0);
    expect(s.pending.c).toBeUndefined();
  });

  it("optimistic with bucket moves the row at once and marks it pending", () => {
    let s = loaded();
    s = viewReducer(s, { type: "decide/optimistic", rfiId: "c", decision: "rejected", bucket: "rejected", viewGen: s.viewGen });
    expect(s.data.review).toHaveLength(0);
    expect(s.data.rejected[0]).toMatchObject({ id: "c", decision: "rejected" });
    expect(s.data.counts.rejected).toBe(1);
    expect(s.pending.c).toBe(true);
  });

  it("settled without bucket (conflict row) replaces the row in place", () => {
    let s = loaded();
    s = viewReducer(s, {
      type: "decide/settled",
      rfiId: "a",
      row: row("a", { decisionVersion: 7, title: "changed" }),
      viewGen: s.viewGen,
    });
    expect(s.data.items.map((r) => r.id)).toEqual(["a", "b"]);
    expect(s.data.items[0]).toMatchObject({ title: "changed", decisionVersion: 7 });
  });

  it("settled keeps customIdentifier-descending order", () => {
    let s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "INC 3" });
    s = viewReducer(s, {
      type: "load/success",
      reqId: 1,
      data: {
        items: [row("x", { customIdentifier: "05900" }), row("y", { customIdentifier: "05800" })],
        review: [row("z", { customIdentifier: "05850" })],
        rejected: [],
      },
    });
    s = viewReducer(s, { type: "decide/settled", row: row("z", { customIdentifier: "05850" }), bucket: "items", viewGen: s.viewGen });
    expect(s.data.items.map((r) => r.id)).toEqual(["x", "z", "y"]);
  });

  it("cached data shows at once and the server response replaces it", () => {
    let s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "INC 1" });
    s = viewReducer(s, { type: "load/cached", reqId: 1, data: data() });
    expect(s.fromCache).toBe(true);
    expect(s.loading).toBe(true);
    s = viewReducer(s, { type: "load/success", reqId: 1, data: { ...data(), items: [] } });
    expect(s.fromCache).toBe(false);
    expect(s.loading).toBe(false);
    expect(s.data.items).toHaveLength(0);
  });

  it("silent reload keeps loading false and the current rows", () => {
    let s = loaded();
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "INC 1", silent: true });
    expect(s.loading).toBe(false);
    expect(s.data.items).toHaveLength(2);
  });

  it("failure records the error and keeps data", () => {
    let s = loaded();
    s = viewReducer(s, { type: "load/start", reqId: 2, view: "INC 1" });
    const err = new Error("x");
    s = viewReducer(s, { type: "load/failure", reqId: 2, error: err });
    expect(s.loading).toBe(false);
    expect(s.error).toBe(err);
    expect(s.data.items).toHaveLength(2);
  });
});
