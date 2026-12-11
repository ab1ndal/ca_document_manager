import { describe, it, expect } from "vitest";
import {
  STALE_VIEW_TEXT, editableViews, pickView, viewListItem, replaceView, draftFromView, draftBaseFilter,
  draftChanges, isDraftDirty, putBody, saveBlockers, visibilityOptions, tryBody, tryBaseBody, saveOutcome,
  toggleColumn, removeColumn, takeOffColumn, isRemovableColumn, addColumn, moveColumn, nudgeColumn, saveBarText, NAME_REQUIRED, reconcileListing,
} from "../viewsConfig.js";
import { SHARED_REASON } from "../views.js";
import { ApiError } from "../api.js";
import { emptyCondition } from "../conditions.js";

const leaf = { field: "title", op: "contains", values: ["x"] };
const cond = (...children) => ({ v: 1, kind: "rfi", root: { all: children } });
const schema = { fields: [{ key: "title", name: "Title", valueKind: "text", operators: ["contains"] }], statusGroups: [], tagSets: [], people: [] };

const view = (id, extra = {}) => ({
  id, name: id.toUpperCase(), visibility: "shared", position: 0, version: 3, canEdit: true, canEditBase: false,
  filter: emptyCondition(), baseFilter: null, query: "", columns: [], hasReview: false, ...extra,
});
const base = { include: cond(leaf), review: null };

describe("list", () => {
  it("lists only editable views: shared by position, then mine by name", () => {
    const listing = { views: [view("b", { visibility: "private", name: "Zed" }), view("c", { position: 2 }), view("a", { position: 1 }),
      view("n", { canEdit: false }), view("m", { visibility: "private", name: "Amy" })] };
    expect(editableViews(listing).map((v) => v.id)).toEqual(["a", "c", "m", "b"]);
    expect(editableViews(null)).toEqual([]);
  });
  it("picks by id, else the first", () => {
    const vs = [view("a"), view("b")];
    expect(pickView(vs, "b").id).toBe("b");
    expect(pickView(vs, "gone").id).toBe("a");
    expect(pickView([], "a")).toBeNull();
  });
  it("words a row without ids", () => {
    expect(viewListItem(view("a", { name: "INC 1", hasReview: true }))).toEqual({ id: "a", name: "INC 1", badge: "Shared", hint: "" });
    expect(viewListItem(view("a", { rulePreset: { preset: "label", v: 1, tagSet: "inc", value: 1, where: ["title"] } })).hint).toBe("Label view");
    expect(JSON.stringify(viewListItem(view("a", { hasReview: true })))).not.toMatch(/review pile/i);
    expect(viewListItem(view("p", { visibility: "private" })).badge).toBe("Only me");
  });
  it("swaps a returned view into the listing", () => {
    const next = replaceView({ views: [view("a"), view("b")] }, view("b", { name: "New", version: 9 }));
    expect(next.views[1]).toMatchObject({ name: "New", version: 9 });
    expect(next.views[0].name).toBe("A");
  });
});

describe("draft", () => {
  it("starts from the view and is clean", () => {
    const v = view("a", { baseFilter: base, query: "q" });
    const d = draftFromView(v);
    expect(d.usesReview).toBe(false);
    expect(d.query).toBe("q");
    expect(isDraftDirty(d, v, { canEditBase: true })).toBe(false);
  });
  it("sends only what changed with the version", () => {
    const v = view("a", { baseFilter: base });
    const d = { ...draftFromView(v), name: " Renamed ", query: "fire" };
    expect(putBody(d, v, { canEditBase: true })).toEqual({ version: 3, name: "Renamed", query: "fire" });
  });
  it("sends the base filter only with permission; review is null when off", () => {
    const v = view("a", { baseFilter: base });
    const d = { ...draftFromView(v), usesReview: true, review: cond(leaf) };
    expect(draftChanges(d, v, { canEditBase: false })).toEqual({});
    expect(draftChanges(d, v, { canEditBase: true }).baseFilter).toEqual({ include: base.include, review: cond(leaf) });
    expect(draftBaseFilter({ ...d, usesReview: false }).review).toBeNull();
  });
  it("a view without a base filter never sends one", () => {
    const v = view("a");
    expect(draftChanges({ ...draftFromView(v), include: cond(leaf) }, v, { canEditBase: true })).toEqual({});
  });
  it("detects a review pile on a view", () => {
    const d = draftFromView(view("a", { baseFilter: { include: cond(leaf), review: cond(leaf) } }));
    expect(d.usesReview).toBe(true);
  });
});

describe("checks", () => {
  it("needs a name and a rule in List RFIs when", () => {
    const v = view("a", { baseFilter: base });
    const d = { ...draftFromView(v), name: " ", include: emptyCondition() };
    const out = saveBlockers(d, v, schema, { canEditBase: true });
    expect(out[0]).toBe(NAME_REQUIRED);
    expect(out.some((l) => l.startsWith("List RFIs when: "))).toBe(true);
    expect(saveBlockers(draftFromView(v), v, schema, { canEditBase: true })).toEqual([]);
  });
  it("checks Send to Needs review only while it is on, base only with permission", () => {
    const v = view("a", { baseFilter: base });
    const d = { ...draftFromView(v), include: emptyCondition(), usesReview: true, review: emptyCondition() };
    expect(saveBlockers(d, v, schema, { canEditBase: false })).toEqual([]);
    expect(saveBlockers(d, v, schema, { canEditBase: true }).some((l) => l.startsWith("Send to Needs review when: "))).toBe(true);
  });
  it("sharing is disabled with the reason without permission", () => {
    const o = visibilityOptions({ canCreateShared: false }, view("p", { visibility: "private" }));
    expect(o.find((c) => c.value === "shared")).toMatchObject({ disabled: true, reason: SHARED_REASON });
    expect(visibilityOptions({ canCreateShared: true }, view("p")).every((c) => !c.disabled)).toBe(true);
  });
});

describe("try it bodies", () => {
  it("holds back while the editor has errors", () => {
    expect(tryBody("filter", cond({ field: "title", op: "contains", values: [] }), schema)).toBeNull();
    expect(tryBody("filter", cond(leaf), schema, { viewId: "a" })).toEqual({ kind: "rfi", target: "filter", condition: cond(leaf), viewId: "a" });
    expect(tryBody("filter", emptyCondition(), schema, { requireLeaf: true })).toBeNull();
  });
  it("tries the whole base filter", () => {
    const d = draftFromView(view("a", { baseFilter: base }));
    expect(tryBaseBody(d, schema, "a")).toEqual({ kind: "rfi", target: "base", baseFilter: { include: base.include, review: null }, viewId: "a" });
    expect(tryBaseBody({ ...d, usesReview: true, review: emptyCondition() }, schema, "a")).toBeNull();
  });
});

describe("saveOutcome", () => {
  it("stale: adopts the returned view, message verbatim", () => {
    const cur = view("a", { version: 4 });
    const o = saveOutcome(new ApiError(409, { error: "stale_view", view: cur }));
    expect(o).toEqual({ kind: "stale", view: cur, text: "Someone else changed this view — your edit was not saved." });
    expect(STALE_VIEW_TEXT).toBe(o.text);
  });
  it("words other failures, never codes", () => {
    expect(saveOutcome(new ApiError(409, { error: "duplicate_name" })).lines[0]).toMatch(/already have a view/);
    expect(saveOutcome(new ApiError(422, { error: "invalid_condition", messages: ["Add at least one condition"] })).lines).toEqual(["Add at least one condition"]);
    expect(saveOutcome(new ApiError(500, { error: "boom" })).lines[0]).toMatch(/Couldn't save/);
  });
});

describe("columns", () => {
  const cols = [{ key: "a", label: "A", enabled: true, order: 1 }, { key: "b", label: "B", enabled: true, order: 2 }, { key: "c", label: "C", enabled: false, order: 3 }];
  it("toggles, removes and renumbers", () => {
    expect(toggleColumn(cols, "a")[0].enabled).toBe(false);
    expect(removeColumn(cols, "a").map((c) => [c.key, c.order])).toEqual([["b", 1], ["c", 2]]);
  });
  it("removeColumn refuses locked (required) and NYA columns; takeOffColumn doesn't check", () => {
    const withNya = [...cols, { key: "nya:hot", label: "Hot", enabled: true, order: 4 }];
    expect(removeColumn(withNya, "a", new Set(["a"]))).toBe(withNya);
    expect(removeColumn(withNya, "nya:hot")).toBe(withNya);
    expect(isRemovableColumn("b", new Set(["a"]))).toBe(true);
    expect(isRemovableColumn("nya:hot", new Set())).toBe(false);
    expect(takeOffColumn(withNya, "nya:hot").map((c) => c.key)).toEqual(["a", "b", "c"]);
  });
  it("adds once", () => {
    expect(addColumn(cols, { key: "d", label: "D", type: "string" })[3]).toMatchObject({ key: "d", order: 4, enabled: true });
    expect(addColumn(cols, { key: "a", label: "A" })).toBe(cols);
  });
  it("moves by drag and by nudge over the shown subset", () => {
    expect(moveColumn(cols, "c", "a").map((c) => c.key)).toEqual(["c", "a", "b"]);
    expect(moveColumn(cols, "a", "a")).toBe(cols);
    expect(nudgeColumn(cols, [cols[0], cols[2]], 0, 1).map((c) => c.key)).toEqual(["c", "b", "a"]);
    expect(nudgeColumn(cols, cols, 0, -1)).toBe(cols);
  });
});

describe("saveBarText", () => {
  it("says what is going on", () => {
    expect(saveBarText({ dirty: true, saving: true, blockers: [] })).toBe("Saving…");
    expect(saveBarText({ dirty: true, saving: false, blockers: [NAME_REQUIRED] })).toBe(NAME_REQUIRED);
    expect(saveBarText({ dirty: true, saving: false, blockers: [] })).toBe("Unsaved changes");
    expect(saveBarText({ dirty: false, saving: false, blockers: [] })).toBe("No changes");
  });
  it("repeats who a save reaches when there is one", () => {
    const scope = { name: "INC 3", visibility: "shared" };
    expect(saveBarText({ dirty: true, saving: false, blockers: [], scope })).toBe("Unsaved changes · Saves for INC 3 · everyone on the project");
    expect(saveBarText({ dirty: false, saving: false, blockers: [], scope: { name: "Mine", visibility: "private" } }))
      .toBe("No changes · Saves for Mine · only you");
    expect(saveBarText({ dirty: true, saving: false, blockers: [NAME_REQUIRED], scope })).toBe(NAME_REQUIRED);
  });
});

describe("reconcileListing", () => {
  const cur = { mode: "conditions", views: [view("a", { version: 3 }), view("b")] };
  const next = { mode: "conditions", views: [view("a", { version: 4, name: "Theirs" }), view("b")] };
  it("dirty draft + newer version: keeps the on-screen view and shows the notice", () => {
    const out = reconcileListing(cur, next, "a", true);
    expect(out.notice).toBe(STALE_VIEW_TEXT);
    expect(out.listing.views[0]).toBe(cur.views[0]);
    expect(out.listing.views[1]).toBe(next.views[1]);
  });
  it("clean draft: adopts the reload", () => {
    expect(reconcileListing(cur, next, "a", false)).toEqual({ listing: next, notice: "" });
  });
  it("dirty but the edited view did not change: adopts", () => {
    expect(reconcileListing(cur, next, "b", true).listing).toBe(next);
    expect(reconcileListing(null, next, null, false).listing).toBe(next);
  });
});

describe("saveOutcome: NYA column refusals", () => {
  it("a view made private while it owns NYA columns names them", () => {
    const o = saveOutcome(new ApiError(409, { error: "view_has_internal_columns", columns: ["Hot", "Notes"] }));
    expect(o).toEqual({ kind: "error", lines: ["Archive this view's NYA columns first: Hot, Notes."] });
  });
  it("another view's or an unknown NYA column in the list is said in words", () => {
    expect(saveOutcome(new ApiError(400, { error: "foreign_internal_column" })).lines[0]).toMatch(/another view's NYA column/);
    expect(saveOutcome(new ApiError(400, { error: "unknown_internal_column" })).lines[0]).toMatch(/NYA column that no longer exists/);
  });
});
