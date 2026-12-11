// ConfigTab "Views" tab (conditions mode): the editable views, a draft per view, the PUT patch,
// the checks before saving and how a failed save reads. Every word the tab shows comes from here.

import { clientErrors, emptyCondition } from "./conditions.js";
import { DEFAULT_KIND, normalizeKind } from "./itemKinds.js";
import { SHARED_REASON, TRY_IT_FAILED, tryItErrorText } from "./views.js";
import { saveScopeText } from "./columnsPanel.js";
import { viewHasColumnsText } from "./internalColumnsPanel.js";
import { isNyaKey } from "./internalColumns.js";
import { labelPreset, presetProblem } from "./viewRule.js";

export * from "./viewRule.js";

export const STALE_VIEW_TEXT = "Someone else changed this view — your edit was not saved.";
export const NO_EDITABLE_VIEWS = "You can't edit any views in this project yet. Save a view of your own from the RFI list.";
export const NAME_REQUIRED = "Give the view a name.";
export const SAVE_FAILED = "Couldn't save this view. Your changes are still here; try again.";
export const DUPLICATE_NAME = "You already have a view with this name. Pick another name.";

/** A view save whose columns list NYA columns it may not (400), in words. */
export const NYA_KEY_ERRORS = {
  foreign_internal_column: "The columns include another view's NYA column. Take it off this view, then save.",
  unknown_internal_column: "The columns include an NYA column that no longer exists. Take it off this view, then save.",
};
export const TOO_MANY_PRIVATE = "You have reached the limit of personal views. Delete one first.";

export const VISIBILITY_CHOICES = [
  { value: "private", label: "Only me" },
  { value: "shared", label: "Everyone on the project" },
];

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const sameJson = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

/** The views the user may edit: shared ones by position, then their own by name. */
export function editableViews(listing) {
  const list = (Array.isArray(listing?.views) ? listing.views : []).filter((v) => v.canEdit === true);
  const name = (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
  return [
    ...list.filter((v) => v.visibility === "shared").sort((a, b) => (a.position ?? 0) - (b.position ?? 0)),
    ...list.filter((v) => v.visibility !== "shared").sort(name),
  ];
}

/** The selected view, or the first editable one when the choice is gone. */
export function pickView(views, id) {
  return views.find((v) => v.id === id) ?? views[0] ?? null;
}

/** The list hint of a view built from the label form. */
export const LABEL_VIEW_HINT = "Label view";

/** One row of the view list: {id, name, badge, hint}; hint "Label view" for a label preset, else none. */
export function viewListItem(view) {
  return {
    id: view.id,
    name: view.name,
    badge: view.visibility === "shared" ? "Shared" : "Only me",
    hint: isObject(view.rulePreset) && view.rulePreset.preset === "label" ? LABEL_VIEW_HINT : "",
  };
}

/** The listing with `view` swapped in for the one it replaces (a returned view after a save). */
export function replaceView(listing, view) {
  if (!listing || !isObject(view)) return listing;
  return { ...listing, views: listing.views.map((v) => (v.id === view.id ? view : v)) };
}

/**
 * A freshly loaded listing against the one on screen: {listing, notice}. While the draft of the
 * selected view is unsaved and the reload carries a newer version of that view, the on-screen
 * copy stays (the draft keeps its edits) and the stale notice is shown; otherwise the reload is
 * adopted.
 */
export function reconcileListing(current, incoming, selectedId, dirty) {
  const mine = current?.views?.find((v) => v.id === selectedId);
  const theirs = incoming?.views?.find((v) => v.id === selectedId);
  if (dirty && mine && theirs && theirs.version !== mine.version) {
    return { listing: replaceView(incoming, mine), notice: STALE_VIEW_TEXT };
  }
  return { listing: incoming, notice: "" };
}

const hasReviewPile = (view) => isObject(view?.baseFilter) && isObject(view.baseFilter.review);

/** Whether a view has a base filter at all (only then is "The rule" section offered). */
export const hasBaseFilter = (view) => isObject(view?.baseFilter);

/**
 * The editable copy of a view. Conditions that are missing start empty. Its columns are edited
 * only by Table columns (ColumnsPanel); Edit views leaves them as loaded, so it never sends them.
 */
export function draftFromView(view) {
  return {
    name: view.name ?? "",
    visibility: view.visibility === "shared" ? "shared" : "private",
    query: view.query ?? "",
    columns: Array.isArray(view.columns) ? view.columns : [],
    filter: isObject(view.filter) ? view.filter : emptyCondition(),
    include: isObject(view.baseFilter?.include) ? view.baseFilter.include : emptyCondition(),
    review: hasReviewPile(view) ? view.baseFilter.review : emptyCondition(),
    usesReview: hasReviewPile(view),
    // A label view is edited with the small form (`preset`); `custom` = the raw editor.
    preset: labelPreset(view) ? { ...view.rulePreset, where: [...view.rulePreset.where] } : null,
    custom: !labelPreset(view),
  };
}

/**
 * The draft turned into custom conditions ("Edit as custom conditions"): the raw editor opens
 * on `start` ({include, review}); saving then sends them, replacing the label rule.
 */
export function draftToCustom(draft, start) {
  return {
    ...draft,
    custom: true,
    include: start.include,
    review: start.review ?? draft.review,
    usesReview: !!start.review,
  };
}

/** The base filter a draft stands for ({include, review}); the review pile is null when off. */
export const draftBaseFilter = (draft) => ({
  include: draft.include,
  review: draft.usesReview ? draft.review : null,
});

/** What changed in a draft against its view: a subset of {name, visibility, query, columns, filter, baseFilter}. */
export function draftChanges(draft, view, { canEditBase = false } = {}) {
  const was = draftFromView(view);
  const out = {};
  if (draft.name.trim() !== was.name) out.name = draft.name.trim();
  if (draft.visibility !== was.visibility) out.visibility = draft.visibility;
  if (draft.query !== was.query) out.query = draft.query;
  if (!sameJson(draft.columns, was.columns)) out.columns = draft.columns;
  if (!sameJson(draft.filter, was.filter)) out.filter = draft.filter;
  if (canEditBase && hasBaseFilter(view)) {
    if (!draft.custom && draft.preset) {
      if (!sameJson(draft.preset, was.preset)) out.baseFilter = draft.preset;
    } else if (!sameJson(draftBaseFilter(draft), draftBaseFilter(was)) || (labelPreset(view) && !isObject(view.baseFilter?.include))) {
      // A stored preset turned custom always sends its conditions (the stored rule is no
      // longer them); a recognised raw rule turned custom is already stored as conditions.
      out.baseFilter = draftBaseFilter(draft);
    }
  }
  return out;
}

export const isDraftDirty = (draft, view, opts) => Object.keys(draftChanges(draft, view, opts)).length > 0;

/** The PUT body: the version the draft started from plus only what changed. */
export const putBody = (draft, view, opts) => ({ version: view.version, ...draftChanges(draft, view, opts) });

// Section and editor words of Edit views; `noun` is the kind's plural ("RFIs", "submittals").
export const NARROW_TITLE = "Narrow this view";
export const RULE_TITLE = "The rule";
export const REVIEW_TITLE = "Send to Needs review when";
export const ADVANCED_TITLE = "Advanced";
export const COLUMNS_LINE = "Columns are set in Table columns.";
export const COLUMNS_LINK = "Open Table columns";
export const listWhenTitle = (noun = "RFIs") => `List ${noun} when`;

/** Problems that stop a save, in words: [] when it can go. */
export function saveBlockers(draft, view, schema, { canEditBase = false, noun = "RFIs" } = {}) {
  const out = [];
  if (!draft.name.trim()) out.push(NAME_REQUIRED);
  const add = (cond, where, opts) => {
    for (const e of clientErrors(cond, schema, opts)) out.push(`${where}: ${e.message}`);
  };
  add(draft.filter, NARROW_TITLE);
  if (canEditBase && hasBaseFilter(view) && !draft.custom && draft.preset) {
    const bad = presetProblem(draft.preset);
    if (bad) out.push(`${RULE_TITLE}: ${bad}`);
  } else if (canEditBase && hasBaseFilter(view)) {
    add(draft.include, listWhenTitle(noun), { requireLeaf: true });
    if (draft.usesReview) add(draft.review, REVIEW_TITLE, { requireLeaf: true });
  }
  return out;
}

/** Visibility choices: sharing is offered only with permission, else disabled with the reason. */
export function visibilityOptions(listing, view) {
  const canShared = listing?.canCreateShared === true || view?.visibility === "shared";
  return VISIBILITY_CHOICES.map((c) => {
    const off = c.value === "shared" && !canShared;
    return { ...c, disabled: off, reason: off ? SHARED_REASON : "" };
  });
}

/** Try-it body for a view's filter (null while the editor still has errors). */
export function tryBody(target, cond, schema, { viewId, requireLeaf = false, kind = DEFAULT_KIND } = {}) {
  if (clientErrors(cond, schema, { requireLeaf }).length) return null;
  const body = { kind: normalizeKind(kind), target, condition: cond };
  if (viewId) body.viewId = viewId;
  return body;
}

/** Try-it body for the whole base filter (null while either half has errors). */
export function tryBaseBody(draft, schema, viewId, kind = DEFAULT_KIND) {
  if (clientErrors(draft.include, schema, { requireLeaf: true }).length) return null;
  if (draft.usesReview && clientErrors(draft.review, schema, { requireLeaf: true }).length) return null;
  return { kind: normalizeKind(kind), target: "base", baseFilter: draftBaseFilter(draft), viewId };
}

/**
 * A failed save in words: {kind: "stale", view, text} when someone else saved first (adopt
 * `view`), else {kind: "error", lines}.
 */
export function saveOutcome(err) {
  const code = err?.body?.error;
  if (err?.status === 409 && code === "stale_view") {
    return { kind: "stale", view: isObject(err.body.view) ? err.body.view : null, text: STALE_VIEW_TEXT };
  }
  if (err?.status === 409 && code === "duplicate_name") return { kind: "error", lines: [DUPLICATE_NAME] };
  if (err?.status === 409 && code === "view_has_internal_columns") {
    return { kind: "error", lines: [viewHasColumnsText(Array.isArray(err.body.columns) ? err.body.columns : [])] };
  }
  if (NYA_KEY_ERRORS[code]) return { kind: "error", lines: [NYA_KEY_ERRORS[code]] };
  if (err?.status === 422 && code === "too_many_private_views") return { kind: "error", lines: [TOO_MANY_PRIVATE] };
  return { kind: "error", lines: tryItErrorText(err).map((l) => (l === TRY_IT_FAILED ? SAVE_FAILED : l)) };
}

// Columns: the same {key, label, enabled, order, type} shape the increment tab saves.

const renumber = (cols) => cols.map((c, i) => ({ ...c, order: i + 1 }));

export const toggleColumn = (cols, key) => cols.map((c) => (c.key === key ? { ...c, enabled: !c.enabled } : c));
/** Take a column off the list, unchecked (an archived NYA column's "Take off this view"). */
export const takeOffColumn = (cols, key) => renumber(cols.filter((c) => c.key !== key));
/**
 * Can the ✕ remove this column from a view? Never a required column (`required`: the kind's
 * required keys, shown or saved off; columnsPanel `requiredKeys`) or an NYA column.
 */
export const isRemovableColumn = (key, required) => !isNyaKey(key) && !required?.has?.(key);
/**
 * Remove an ACC column from a view's list (its field is offered under "Add column" again); a
 * required or NYA column stays (NYA columns keep Show / Archive).
 */
export const removeColumn = (cols, key, required = undefined) =>
  isRemovableColumn(key, required) ? takeOffColumn(cols, key) : cols;

export function addColumn(cols, field) {
  if (cols.some((c) => c.key === field.key)) return cols;
  return renumber([...cols, { key: field.key, label: field.label, enabled: true, order: cols.length + 1, type: field.type }]);
}

/** Move the column `key` to where `toKey` is (drag-and-drop). */
export function moveColumn(cols, key, toKey) {
  const from = cols.findIndex((c) => c.key === key);
  const to = cols.findIndex((c) => c.key === toKey);
  if (from < 0 || to < 0 || from === to) return cols;
  const next = [...cols];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return renumber(next);
}

/** Swap with the next listed column (keyboard route): `shown` is the visible subset, in order. */
export function nudgeColumn(cols, shown, index, delta) {
  const key = shown[index]?.key;
  const toKey = shown[index + delta]?.key;
  if (key === undefined || toKey === undefined) return cols;
  const next = [...cols];
  const i = next.findIndex((c) => c.key === key);
  const j = next.findIndex((c) => c.key === toKey);
  if (i < 0 || j < 0) return cols;
  [next[i], next[j]] = [next[j], next[i]];
  return renumber(next);
}

/**
 * The save bar's status line; with `scope` ({name, visibility} as the save would write them)
 * it also says who the save reaches ("Unsaved changes · Saves for INC 3 · everyone on the project").
 */
export function saveBarText({ dirty, saving, blockers, scope }) {
  if (saving) return "Saving…";
  if (blockers.length) return blockers[0];
  const state = dirty ? "Unsaved changes" : "No changes";
  return scope?.name ? `${state} · ${saveScopeText(scope)}` : state;
}
