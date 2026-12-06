import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  normalizeViews,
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
  selectedViewFromUrl,
  searchWithView,
  rememberView,
  readRememberedView,
  pickerGroups,
  viewSummary,
  isDraftDirty,
  defaultSaveAsName,
  saveAsNameError,
  saveViewBody,
  saveAsBody,
  withView,
  saveViewErrorText,
  STALE_VIEW_TEXT,
  SAVE_VIEW_FAILED,
  viewEmptyMessage,
  viewLoadError,
  rowsRequestUrl,
  viewsLoadFailed,
  VIEWS_LOAD_FAILED,
  columnKeys,
} from "../views.js";
import { addColumn, toggleColumn } from "../viewsConfig.js";
import { ApiError, ForbiddenError, NotFoundError, TimeoutError } from "../api.js";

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

const LISTING = { mode: "conditions", canCreateShared: true, views: [view("inc-1")], notices: [] };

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
    expect(out).toEqual({ mode: "legacy", canCreateShared: false, views: [view("a")], notices: [] });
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

  it("adds group only when not the default", () => {
    expect(viewRowsUrl("inc-1", "", [], "with_nya")).toBe("/views/inc-1/rows");
    expect(viewRowsUrl("inc-1", "roof", ["title"], "closed")).toBe("/views/inc-1/rows?q=roof&fields=title&group=closed");
    expect(viewRowsUrl("inc-1", "", null, "all")).toBe("/views/inc-1/rows?group=all");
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

describe("selectedViewFromUrl", () => {
  const listing = {
    mode: "conditions",
    canCreateShared: false,
    views: [
      view("b", { position: 2 }),
      view("a", { position: 1 }),
      view("mine", { visibility: "private", mine: true, name: "Mine" }),
    ],
  };

  it("takes the URL's view when the listing has it, else the remembered one", () => {
    expect(selectedViewFromUrl(listing, "?project=p&view=mine", "b")).toBe("mine");
    expect(selectedViewFromUrl(listing, "?project=p&view=gone", "b")).toBe("b");
    expect(selectedViewFromUrl(listing, "", "b")).toBe("b");
  });

  it("falls back to the first shared view, then the first of mine, then null", () => {
    expect(selectedViewFromUrl(listing, "?view=gone", "gone")).toBe("a");
    expect(selectedViewFromUrl({ ...listing, views: [listing.views[2]] }, "", null)).toBe("mine");
    expect(selectedViewFromUrl({ ...listing, views: [] }, "", null)).toBeNull();
    expect(selectedViewFromUrl(null, "?view=a", "a")).toBeNull();
  });
});

describe("searchWithView", () => {
  it("sets or removes the view parameter and keeps the others", () => {
    expect(searchWithView("?project=p1", "inc-2")).toBe("?project=p1&view=inc-2");
    expect(searchWithView("?project=p1&view=inc-2", "my view")).toBe("?project=p1&view=my+view");
    expect(searchWithView("?project=p1&view=inc-2", null)).toBe("?project=p1");
    expect(searchWithView("", null)).toBe("");
  });
});

describe("remembered view", () => {
  let ls;
  beforeEach(() => {
    ls = fakeStorage();
    vi.stubGlobal("localStorage", ls);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips per project and survives blocked storage", () => {
    rememberView("p1", "inc-3");
    expect(ls._m.get("cadm:p1:selectedView")).toBe("inc-3");
    expect(readRememberedView("p1")).toBe("inc-3");
    expect(readRememberedView("p2")).toBeNull();
    vi.stubGlobal("localStorage", {
      getItem: () => { throw new Error("blocked"); },
      setItem: () => { throw new Error("blocked"); },
    });
    expect(readRememberedView("p1")).toBeNull();
    expect(() => rememberView("p1", "x")).not.toThrow();
  });
});

describe("pickerGroups", () => {
  it("labels the non-empty groups Shared and My views", () => {
    const views = [view("a"), view("m", { visibility: "private", mine: true, name: "Mine" })];
    expect(pickerGroups({ views }).map((g) => [g.label, g.views.map((v) => v.id)])).toEqual([
      ["Shared", ["a"]],
      ["My views", ["m"]],
    ]);
    expect(pickerGroups({ views: [view("a")] }).map((g) => g.label)).toEqual(["Shared"]);
    expect(pickerGroups(null)).toEqual([]);
  });
});

const SCHEMA = {
  fields: [{ key: "status", name: "Status", valueKind: "status", operators: ["in"] }],
  statusGroups: [{ name: "Open", statuses: [{ id: "open", name: "Open" }] }],
  people: [],
  tagSets: [],
};
const STATUS_OPEN = { v: 1, kind: "rfi", root: { all: [{ field: "status", op: "in", values: ["open"] }] } };

describe("viewSummary", () => {
  it("reads the saved filter summary and the saved search", () => {
    const s = viewSummary(view("a", { filterSummary: "Status is any of Open", query: 'roof OR "curtain wall"' }));
    expect(s).toEqual({
      lines: [{ depth: 0, text: "Status is any of Open" }],
      search: 'Saved search: roof OR "curtain wall"',
      dirty: false,
    });
  });

  it("an empty or missing summary reads All RFIs in scope; no saved search, no line", () => {
    expect(viewSummary(view("a", { filterSummary: "" })).lines).toEqual([{ depth: 0, text: "All RFIs in scope" }]);
    expect(viewSummary(view("a", { query: "  " })).search).toBeNull();
    expect(viewSummary(null).lines).toEqual([{ depth: 0, text: "All RFIs in scope" }]);
  });

  it("an edited filter reads by name from the schema and is marked dirty", () => {
    const s = viewSummary(view("a"), { draft: STATUS_OPEN, schema: SCHEMA });
    const text = s.lines.map((l) => l.text).join(" / ");
    expect(s.dirty).toBe(true);
    // a root "All of" is implied: its rules read at the top level
    expect(s.lines).toEqual([{ depth: 0, text: "Status is any of Open" }]);
    const anyOf = { ...STATUS_OPEN, root: { any: STATUS_OPEN.root.all } };
    expect(viewSummary(view("a"), { draft: anyOf, schema: SCHEMA }).lines).toEqual([
      { depth: 0, text: "Any of", group: true },
      { depth: 1, text: "Status is any of Open" },
    ]);
    expect(text).not.toMatch(/\bopen\b/); // the status id never shows
  });

  it("a draft equal to the saved filter is not dirty and reads the saved summary", () => {
    const v = view("a", { filter: STATUS_OPEN, filterSummary: "Status is any of Open" });
    const s = viewSummary(v, { draft: structuredClone(STATUS_OPEN), schema: SCHEMA });
    expect(s.dirty).toBe(false);
    expect(s.lines).toEqual([{ depth: 0, text: "Status is any of Open" }]);
  });
});

describe("isDraftDirty", () => {
  it("compares the draft with the saved filter", () => {
    expect(isDraftDirty(view("a"), null)).toBe(false);
    expect(isDraftDirty(view("a"), { v: 1, kind: "rfi", root: { all: [] } })).toBe(false);
    expect(isDraftDirty(view("a"), STATUS_OPEN)).toBe(true);
    expect(isDraftDirty(view("a", { filter: null }), { v: 1, kind: "rfi", root: { all: [] } })).toBe(false);
  });
});

describe("defaultSaveAsName", () => {
  it("suggests a copy name that is free among the views", () => {
    const views = [view("a", { name: "INC 3" }), view("b", { name: "inc 3 copy", visibility: "private", mine: true })];
    expect(defaultSaveAsName(views[0], views)).toBe("INC 3 copy 2");
    expect(defaultSaveAsName(view("x", { name: "Open items" }), views)).toBe("Open items copy");
    expect(defaultSaveAsName(null, views)).toBe("New view");
  });

  it("keeps the suggestion within 120 characters", () => {
    expect(defaultSaveAsName(view("x", { name: "a".repeat(120) }), []).length).toBeLessThanOrEqual(120);
  });
});

describe("saveAsNameError", () => {
  const views = [
    view("s", { name: "INC 3" }),
    view("m", { name: "My list", visibility: "private", mine: true }),
  ];

  it("needs a name of 1-120 characters", () => {
    expect(saveAsNameError("   ", "private", views)).toBe("Give the view a name.");
    expect(saveAsNameError("a".repeat(121), "private", views)).toBe("Keep the name to 120 characters or fewer.");
    expect(saveAsNameError("a".repeat(120), "private", views)).toBeNull();
  });

  it("names are unique (case and spacing ignored) among shared views, or among mine", () => {
    expect(saveAsNameError(" inc  3 ", "shared", views)).toBe("A shared view already has this name.");
    expect(saveAsNameError("inc 3", "private", views)).toBeNull();
    expect(saveAsNameError("MY LIST", "private", views)).toBe("You already have a view with this name.");
    expect(saveAsNameError("my list", "shared", views)).toBeNull();
  });
});

describe("save bodies", () => {
  it("Save sends the version and the edited filter", () => {
    expect(saveViewBody(view("a", { version: 4 }), STATUS_OPEN)).toEqual({ version: 4, filter: STATUS_OPEN });
  });

  it("Save as copies the view's filter (or the edit), saved search and columns", () => {
    const cols = [{ key: "title", enabled: true, order: 0 }];
    const src = view("inc-3", { query: "roof", columns: cols, filter: STATUS_OPEN, baseFilter: { include: {} } });
    expect(saveAsBody(src, null, { name: "  Roof  ", visibility: "private" })).toEqual({
      name: "Roof",
      visibility: "private",
      filter: STATUS_OPEN,
      query: "roof",
      columns: cols,
      fromViewId: "inc-3",
    });
    const draft = { v: 1, kind: "rfi", root: { any: [] } };
    expect(saveAsBody(src, draft, { name: "x", visibility: "shared" }).filter).toBe(draft);
    expect(saveAsBody(null, null, { name: "x", visibility: "private" })).toEqual({
      name: "x",
      visibility: "private",
      filter: { v: 1, kind: "rfi", root: { all: [] } },
      query: "",
      columns: [],
    });
  });
});

describe("withView", () => {
  it("puts a saved view in place, or adds a new one", () => {
    const listing = { mode: "conditions", canCreateShared: true, views: [view("a"), view("b")] };
    const next = withView(listing, view("b", { name: "Bee", version: 2 }));
    expect(next.views.map((v) => [v.id, v.name])).toEqual([["a", "A"], ["b", "Bee"]]);
    expect(listing.views[1].name).toBe("B");
    expect(withView(listing, view("c")).views.map((v) => v.id)).toEqual(["a", "b", "c"]);
    expect(withView(null, view("c"))).toBeNull();
    expect(withView(listing, { nope: 1 })).toBe(listing);
  });
});

describe("saveViewErrorText", () => {
  it("words the server's refusals without codes or ids", () => {
    expect(saveViewErrorText(new ApiError(409, { error: "duplicate_name" }))).toEqual([
      "A view with this name already exists — pick another name.",
    ]);
    expect(saveViewErrorText(new ApiError(422, { error: "too_many_private_views" }))).toEqual([
      "You already have 50 views of your own — delete one to save another.",
    ]);
    expect(saveViewErrorText(new ApiError(409, { error: "stale_view", view: {} }))).toEqual([STALE_VIEW_TEXT]);
    expect(
      saveViewErrorText(
        new ApiError(422, { error: "invalid_condition", messages: ["Add at least one condition", "a1b2c3d4-0000-4000-8000-000000000000"] })
      )
    ).toEqual(["Add at least one condition"]);
    expect(saveViewErrorText(new ApiError(422, { error: "invalid_condition", messages: [] }))).toEqual([
      "These filters can't be saved — check them and try again.",
    ]);
  });

  it("falls back to setup wording, then to the save default", () => {
    expect(saveViewErrorText(new ForbiddenError({}))).toEqual(["You don't have permission to do that."]);
    expect(saveViewErrorText(new TimeoutError(8000))).toEqual(["The server is taking too long to answer."]);
    expect(saveViewErrorText(new NotFoundError(null))).toEqual(["This view is no longer available."]);
    expect(saveViewErrorText(new ApiError(500, { error: "boom" }))).toEqual([SAVE_VIEW_FAILED]);
  });
});

describe("viewEmptyMessage", () => {
  it("words an empty list for a view with and without a review pile", () => {
    expect(viewEmptyMessage({ hasReview: true, reviewCount: 2 })).toBe("No RFIs included yet. Check Needs review above.");
    expect(viewEmptyMessage({ hasReview: true, reviewCount: 0 })).toBe("No RFIs in this view yet.");
    expect(viewEmptyMessage({ hasReview: false, q: "roof" })).toBe(
      "No RFIs match this search. Try fewer words, or OR between alternatives."
    );
    expect(viewEmptyMessage({ hasReview: false, q: "" })).toBe("No RFIs match this view's filters.");
  });
});

describe("viewLoadError", () => {
  it("names the view, never its id", () => {
    expect(viewLoadError(new TimeoutError(8000), "INC 3")).toBe("INC 3 is taking too long to load.");
    expect(viewLoadError(new NotFoundError(null), "INC 3")).toBe("This view is no longer available.");
    expect(viewLoadError(new ApiError(500, null), "")).toBe("Couldn't load this view.");
    expect(viewLoadError(null, "x")).toBe("");
  });
});

describe("rowsRequestUrl", () => {
  it("asks a saved view's rows by id", () => {
    expect(rowsRequestUrl({ view: "inc-1", q: "roof", fieldKeys: ["title"] })).toBe(
      "/views/inc-1/rows?q=roof&fields=title"
    );
    expect(rowsRequestUrl({ view: "a b" })).toBe("/views/a%20b/rows");
  });

  it("carries the group (the default one left out)", () => {
    expect(rowsRequestUrl({ view: "inc-1", group: "closed" })).toBe("/views/inc-1/rows?group=closed");
    expect(rowsRequestUrl({ view: "inc-1", q: "a", fieldKeys: ["x"], group: "all" })).toBe("/views/inc-1/rows?q=a&fields=x&group=all");
    expect(rowsRequestUrl({ view: "inc-1", group: "open_other" })).toBe("/views/inc-1/rows?group=open_other");
    expect(rowsRequestUrl({ view: "inc-1", group: "with_nya" })).toBe("/views/inc-1/rows");
  });
});

describe("MainPage view-model: /views 404 is an error, not legacy", () => {
  it("a 404 keeps the cached listing (or none), says the project is gone and moves on", () => {
    const out = viewsLoadFailed(null, new NotFoundError(null));
    expect(out).toEqual({ listing: null, error: "This project is no longer available.", projectGone: true });
    expect(viewsLoadFailed(LISTING, new NotFoundError(null))).toEqual({
      listing: LISTING,
      error: "This project is no longer available. Showing the views from an earlier visit.",
      projectGone: true,
    });
    // never a made-up listing in another mode
    expect(out.listing?.mode).toBeUndefined();
  });

  it("other failures are errors in words, the cached listing kept", () => {
    expect(viewsLoadFailed(LISTING, new ApiError(500, null))).toEqual({
      listing: LISTING,
      error: `${VIEWS_LOAD_FAILED} Showing the views from an earlier visit.`,
      projectGone: false,
    });
    expect(viewsLoadFailed(null, new Error("unexpected shape")).error).toBe(VIEWS_LOAD_FAILED);
    expect(viewsLoadFailed(undefined, new TimeoutError(8000))).toEqual({
      listing: null,
      error: "The views are taking too long to load.",
      projectGone: false,
    });
    expect(viewsLoadFailed(null, new ForbiddenError(null)).projectGone).toBe(true);
    expect(viewsLoadFailed(null, new ApiError(0, null)).error).toBe("Can't reach the server.");
  });
});

describe("columnKeys", () => {
  it("reads the columns the Views tab writes: enabled ones, in order", () => {
    let cols = addColumn([], { key: "title", label: "Title", type: "string" });
    cols = addColumn(cols, { key: "status", label: "Status", type: "string" });
    cols = addColumn(cols, { key: "dueDate", label: "Due", type: "date" });
    cols = toggleColumn(cols, "status");
    expect(columnKeys(cols)).toEqual(["title", "dueDate"]);
    expect(columnKeys([{ key: "b", enabled: true, order: 2 }, { key: "a", enabled: true, order: 1 }])).toEqual(["a", "b"]);
    expect(columnKeys(null)).toEqual([]);
    expect(columnKeys([null, { enabled: true }])).toEqual([]);
  });
});

describe("saveAsBody: copying NYA columns", () => {
  const src = { id: "v3", name: "INC 3", filter: { v: 1 }, query: "", columns: [] };
  it("asks for empty copies only for a shared copy when ticked", () => {
    expect(saveAsBody(src, null, { name: "x", visibility: "shared", copyInternalColumns: true }).copyInternalColumns).toBe(true);
    expect(saveAsBody(src, null, { name: "x", visibility: "private", copyInternalColumns: true })).not.toHaveProperty("copyInternalColumns");
    expect(saveAsBody(src, null, { name: "x", visibility: "shared" })).not.toHaveProperty("copyInternalColumns");
  });
});
