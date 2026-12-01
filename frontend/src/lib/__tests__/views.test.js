import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  normalizeViews,
  isConditionsMode,
  groupViews,
  saveAsOptions,
  SHARED_REASON,
  readCachedViews,
  saveCachedViews,
  viewRowsUrl,
  createTryIt,
  tryItText,
  tryItErrorText,
  TRY_IT_FAILED,
} from "../views.js";
import { ApiError, ForbiddenError, TimeoutError } from "../api.js";

describe("tryItErrorText", () => {
  it("passes the server's plain-language checks through, never ids", () => {
    const err = new ApiError(422, { error: "invalid_condition", errors: ["Due date: 'before' needs a date", "a1b2c3d4-0000-4000-8000-000000000000"] });
    expect(tryItErrorText(err)).toEqual(["Due date: 'before' needs a date"]);
    expect(tryItErrorText(new ApiError(422, { messages: ["Add at least one condition"] }))).toEqual(["Add at least one condition"]);
  });

  it("falls back to setup wording, then to the Try-it default", () => {
    expect(tryItErrorText(new ForbiddenError({}))).toEqual(["You don't have permission to do that."]);
    expect(tryItErrorText(new TimeoutError(8000))).toEqual(["The server is taking too long to answer."]);
    expect(tryItErrorText(new ApiError(422, { error: "weird_code" }))).toEqual([TRY_IT_FAILED]);
  });
});

const view = (id, extra = {}) => ({
  id,
  name: id.toUpperCase(),
  visibility: "shared",
  mine: false,
  hasReview: false,
  position: 0,
  version: 1,
  canEdit: false,
  canEditBase: false,
  filter: { v: 1, kind: "rfi", root: { all: [] } },
  baseFilter: null,
  filterSummary: "All RFIs in scope",
  query: "",
  columns: [],
  ...extra,
});

const LISTING = { mode: "conditions", canCreateShared: true, views: [view("inc-1")] };

describe("normalizeViews", () => {
  it("keeps a well-formed listing", () => {
    expect(normalizeViews(LISTING)).toEqual(LISTING);
  });

  it("rejects wrong shapes and drops malformed views", () => {
    expect(normalizeViews(null)).toBeNull();
    expect(normalizeViews([])).toBeNull();
    expect(normalizeViews({ mode: "conditions" })).toBeNull();
    expect(normalizeViews({ mode: 3, views: [] })).toBeNull();
    const out = normalizeViews({ mode: "legacy", views: [view("a"), { id: "b" }, null, { name: "c" }] });
    expect(out).toEqual({ mode: "legacy", canCreateShared: false, views: [view("a")] });
  });
});

describe("isConditionsMode", () => {
  it("is true only for a conditions listing", () => {
    expect(isConditionsMode(null)).toBe(false);
    expect(isConditionsMode(undefined)).toBe(false);
    expect(isConditionsMode({ mode: "legacy", views: [] })).toBe(false);
    expect(isConditionsMode({ mode: "shadow", views: [] })).toBe(false);
    expect(isConditionsMode(LISTING)).toBe(true);
  });
});

describe("groupViews", () => {
  it("orders shared by position and my views by name", () => {
    const views = [
      view("b", { position: 2 }),
      view("p2", { visibility: "private", mine: true, name: "zeta" }),
      view("a", { position: 1 }),
      view("p1", { visibility: "private", mine: true, name: "Alpha" }),
      view("p3", { visibility: "private", mine: true, name: "beta" }),
    ];
    const { shared, mine } = groupViews(views);
    expect(shared.map((v) => v.id)).toEqual(["a", "b"]);
    expect(mine.map((v) => v.name)).toEqual(["Alpha", "beta", "zeta"]);
    expect(groupViews(null)).toEqual({ shared: [], mine: [] });
  });
});

describe("saveAsOptions", () => {
  it("allows sharing when the server says so", () => {
    expect(saveAsOptions({ permissions: ["view", "edit_rules"] }, LISTING)).toEqual({ canShared: true, sharedReason: null });
  });

  it("explains why sharing is off", () => {
    const listing = { ...LISTING, canCreateShared: false };
    expect(saveAsOptions({ permissions: ["view"] }, listing)).toEqual({ canShared: false, sharedReason: SHARED_REASON });
    expect(SHARED_REASON).toBe("You can save views for yourself. Sharing needs permission to edit rules.");
  });

  it("without a listing, falls back to the project's permissions", () => {
    expect(saveAsOptions({ permissions: ["edit_rules"] }, null).canShared).toBe(true);
    expect(saveAsOptions({ permissions: ["view"] }, null).canShared).toBe(false);
  });
});

function fakeStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    _m: m,
  };
}

describe("cached views", () => {
  let ls;
  beforeEach(() => {
    ls = fakeStorage();
    vi.stubGlobal("localStorage", ls);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips per project under the project's key", () => {
    saveCachedViews("p1", LISTING);
    expect(ls._m.has("cadm:p1:views")).toBe(true);
    expect(readCachedViews("p1")).toEqual(LISTING);
    expect(readCachedViews("p2")).toBeNull();
  });

  it("ignores bad shapes and corrupt or blocked storage", () => {
    saveCachedViews("p1", { nope: true });
    expect(ls._m.size).toBe(0);
    ls.setItem("cadm:p1:views", "{bad");
    expect(readCachedViews("p1")).toBeNull();
    vi.stubGlobal("localStorage", {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("blocked"); },
    });
    expect(readCachedViews("p1")).toBeNull();
    expect(() => saveCachedViews("p1", LISTING)).not.toThrow();
  });
});

describe("viewRowsUrl", () => {
  it("builds the rows path with optional search and fields", () => {
    expect(viewRowsUrl("inc-1")).toBe("/views/inc-1/rows");
    expect(viewRowsUrl("my view", "roof leak", ["title", "status"])).toBe(
      "/views/my%20view/rows?q=roof+leak&fields=title%2Cstatus"
    );
    expect(viewRowsUrl("v", "", [])).toBe("/views/v/rows");
  });
});

describe("createTryIt", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  function fakeApi() {
    const calls = [];
    return {
      calls,
      post: vi.fn((path, body, opts) => {
        let resolve;
        let reject;
        const p = new Promise((res, rej) => { resolve = res; reject = rej; });
        opts.signal.addEventListener("abort", () => {
          const e = new Error("Aborted");
          e.name = "AbortError";
          reject(e);
        });
        calls.push({ path, body, signal: opts.signal, resolve, reject });
        return p;
      }),
    };
  }

  it("debounces: only the last body within the delay is sent", async () => {
    const api = fakeApi();
    const onResult = vi.fn();
    const t = createTryIt(api);
    t.run({ n: 1 }, onResult);
    vi.advanceTimersByTime(399);
    t.run({ n: 2 }, onResult);
    vi.advanceTimersByTime(399);
    expect(api.post).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(api.calls.map((c) => [c.path, c.body])).toEqual([["/conditions/try", { n: 2 }]]);
    api.calls[0].resolve({ count: 3 });
    await vi.runAllTimersAsync();
    expect(onResult).toHaveBeenCalledWith({ result: { count: 3 } });
  });

  it("aborts the previous request and ignores its late reply", async () => {
    const api = fakeApi();
    const onResult = vi.fn();
    const t = createTryIt(api, { delayMs: 10 });
    t.run({ n: 1 }, onResult);
    vi.advanceTimersByTime(10);
    t.run({ n: 2 }, onResult);
    expect(api.calls[0].signal.aborted).toBe(true);
    api.calls[0].resolve({ count: 1 }); // late: already aborted, must be ignored
    vi.advanceTimersByTime(10);
    api.calls[1].resolve({ count: 2 });
    await vi.runAllTimersAsync();
    expect(onResult.mock.calls).toEqual([[{ result: { count: 2 } }]]);
  });

  it("reports errors but never aborts", async () => {
    const api = fakeApi();
    const onResult = vi.fn();
    const t = createTryIt(api, { delayMs: 0 });
    t.run({}, onResult);
    vi.advanceTimersByTime(0);
    const err = new Error("boom");
    api.calls[0].reject(err);
    await vi.runAllTimersAsync();
    expect(onResult.mock.calls).toEqual([[{ error: err }]]);
  });

  it("cancel drops a pending run and aborts the one in flight", async () => {
    const api = fakeApi();
    const onResult = vi.fn();
    const t = createTryIt(api, { delayMs: 5 });
    t.run({}, onResult);
    t.cancel();
    vi.advanceTimersByTime(10);
    expect(api.post).not.toHaveBeenCalled();
    t.run({}, onResult);
    vi.advanceTimersByTime(5);
    t.cancel();
    expect(api.calls[0].signal.aborted).toBe(true);
    await vi.runAllTimersAsync();
    expect(onResult).not.toHaveBeenCalled();
  });
});

describe("tryItText", () => {
  it("words the count, split, delta and examples", () => {
    const result = {
      count: 1234,
      counts: { items: 1200, review: 34 },
      delta: { added: 5, removed: 2 },
      examples: [{ id: "a1b2c3d4-0000-4000-8000-000000000000", customIdentifier: "0042", title: "Roof", why: "Status is Open" }],
      errors: [],
      durationMs: 12,
    };
    expect(tryItText(result, "base")).toEqual({
      headline: "1,234 RFIs match",
      split: "1,200 included · 34 to review",
      delta: "+5 / −2 vs saved",
      examples: [{ key: "a1b2c3d4-0000-4000-8000-000000000000", number: "0042", title: "Roof", why: "Status is Open" }],
      errors: [],
    });
  });

  it("uses the singular for one RFI and leaves out what the reply lacks", () => {
    expect(tryItText({ count: 1, examples: [] }, "filter")).toEqual({ headline: "1 RFI matches", examples: [], errors: [] });
  });

  it("caps examples at 10 and passes plain-language errors through", () => {
    const examples = Array.from({ length: 12 }, (_, i) => ({ id: `r${i}`, customIdentifier: `${i}`, title: "t", why: "w" }));
    const out = tryItText({ count: 0, examples, errors: ["Add at least one condition"] }, "scope");
    expect(out.examples).toHaveLength(10);
    expect(out.errors).toEqual(["Add at least one condition"]);
  });

  it("words the received target as changes plus pending", () => {
    expect(tryItText({ count: 3, pending: 2, examples: [] }, "received")).toEqual({
      headline: "3 RFIs would get a different received date",
      pending: "2 RFIs have no history yet",
      examples: [],
      errors: [],
    });
  });
});
