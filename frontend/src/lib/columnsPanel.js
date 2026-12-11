// The Columns panel (and the column lists of Edit views): which columns a view lists, which are
// locked, which Project setup hides, what can be added and who a save reaches. A save goes
// through the view PUT only. Every word the panel shows comes from here.

import { NYA_COLUMN, UNNAMED_FIELD, fieldLabel, isOpaqueId, sourceColumns, sourcePickerFields } from "./fieldCatalog.js";
import { isNyaKey } from "./internalColumns.js";
import { DEFAULT_KIND, kindUi } from "./itemKinds.js";

/** Columns every table keeps: shown with a lock ("Always shown") instead of a Show switch. */
export const REQUIRED_COLUMN_KEYS = new Set(["customIdentifier", "title", "question", "receivedByNyaAt", "respondedByNyaAt", "dueDate"]);

export const ALWAYS_SHOWN = "Always shown";
export const HIDDEN_GROUP = "Hidden for this project";
export const HIDDEN_HINT = "Hidden in Project setup → Fields. Show them there to list them here again.";
/** The ✕ on an ACC column row: drops it from the view's list (applied on Save). */
export const REMOVE_COLUMN = "Remove from this view";
/** Said politely once a column is removed. */
export const removedText = (label) => `${label} removed from this view`;
/** A saved column whose field the catalog no longer lists (removed from the ACC template). */
export const GONE_HINT = "No longer in ACC's field list";

/** Picker categories, in the order they are offered. */
export const CATEGORY_LABELS = {
  core: "Core fields",
  dates: "Date fields",
  people: "People fields",
  workflow: "Workflow fields",
  location: "Location fields",
  attachments: "Attachments",
  responses: "Responses",
  customAttributes: "Custom fields",
  nya: "NYA columns",
  other: "Other fields",
};

const sameJson = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

// ------------------------------------------------------------------ who a save reaches

/** Who sees a view's columns, in words. */
export const audienceOf = (visibility) => (visibility === "shared" ? "everyone on the project" : "only you");

/** "INC 3 · everyone on the project". */
export const scopeText = ({ name, visibility }) => `${name} · ${audienceOf(visibility)}`;

/** Panel subtitle: "INC 3 · everyone on the project sees these columns". */
export const panelSubtitle = ({ name, visibility }) =>
  `${scopeText({ name, visibility })} ${visibility === "shared" ? "sees" : "see"} these columns`;

/** Save bar: "Saves for INC 3 · everyone on the project". */
export const saveScopeText = (scope) => `Saves for ${scopeText(scope)}`;

/** Success toast: "Columns saved for INC 3 · everyone on the project". */
export const savedToastText = (scope) => `Columns saved for ${scopeText(scope)}`;

// ------------------------------------------------------------------ rows

/** The kind's required columns (shown or saved off): never removed from a view. */
export const requiredKeys = (kind = DEFAULT_KIND) =>
  kind === DEFAULT_KIND ? REQUIRED_COLUMN_KEYS : new Set(kindUi(kind).requiredColumns);

/** Required columns shown in `savedColumns`: these get the lock (a required column saved off keeps its switch). */
export function lockedKeys(savedColumns, kind = DEFAULT_KIND) {
  const required = requiredKeys(kind);
  return new Set(
    (Array.isArray(savedColumns) ? savedColumns : [])
      .filter((c) => c && required.has(c.key) && c.enabled)
      .map((c) => c.key)
  );
}

const savedLabel = (label) =>
  typeof label === "string" && label.trim() && !isOpaqueId(label.trim()) ? label.trim() : UNNAMED_FIELD;

/**
 * The panel's rows: `listed` = the columns as the table would list them (in order, catalog
 * names, `unnamed` marked, `locked` from `locked`, NYA columns marked `nya` with their
 * definition), `hidden` = saved columns whose field Project setup hides ({key, label}), `gone` =
 * saved columns whose field the catalog no longer lists ({key, label}: the saved label, else the
 * neutral "Unnamed field", never an id). Saved NYA (`nya:`) columns are never in `gone`: one
 * whose column is archived, another view's or unknown is in `archived` ({key, label, reason:
 * "archived"}); while the NYA columns aren't loaded, every one is in `notLoaded` ({key, label,
 * reason: "not_loaded"}). Nothing is ever dropped silently: all stay in `columns` and are kept
 * on save. opts.viewId: the view the columns belong to.
 */
export function columnRows(columns, source, locked, { viewId = null } = {}) {
  const cols = Array.isArray(columns) ? columns : [];
  const shownCols = sourceColumns(cols, source, { viewId }).filter((c) => !c.notLoaded);
  const listed = shownCols.map((c) => ({
    key: c.key,
    label: c.label,
    enabled: !!c.enabled,
    unnamed: c.unnamed === true,
    locked: locked.has(c.key),
    ...(c.internal ? { nya: true, internal: c.internal } : {}),
  }));
  const listedKeys = new Set(listed.map((r) => r.key));
  const hidden = [];
  const gone = [];
  const archived = [];
  const notLoaded = [];
  const internalLoaded = Array.isArray(source?.internal);
  const byKey = source?.catalog ? new Map(source.catalog.fields.map((f) => [f.key, f])) : null;
  for (const c of cols) {
    if (!c || typeof c !== "object") continue;
    if (isNyaKey(c.key)) {
      if (listedKeys.has(c.key)) continue;
      const label = nyaLabel(c.label);
      if (internalLoaded) archived.push({ key: c.key, label, reason: "archived" });
      else notLoaded.push({ key: c.key, label, reason: "not_loaded" });
      continue;
    }
    if (!byKey) continue;
    const field = byKey.get(c.key);
    if (field?.hidden) hidden.push({ key: c.key, label: fieldLabel(field) });
    else if (!field) gone.push({ key: c.key, label: savedLabel(c.label) });
  }
  return { listed, hidden, gone, archived, notLoaded };
}

const nyaLabel = (label) =>
  typeof label === "string" && label.trim() && !isOpaqueId(label.trim()) ? label.trim() : NYA_COLUMN;

/** Fields that can still be added, grouped: [{category, label, fields}] in CATEGORY_LABELS order. */
export function availableByCategory(columns, source, { viewId = null } = {}) {
  const have = new Set((Array.isArray(columns) ? columns : []).map((c) => c?.key));
  const groups = new Map();
  for (const f of sourcePickerFields(source, { viewId })) {
    if (have.has(f.key)) continue;
    const category = CATEGORY_LABELS[f.category] ? f.category : "other";
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(f);
  }
  return Object.keys(CATEGORY_LABELS)
    .filter((c) => groups.has(c))
    .map((c) => ({ category: c, label: CATEGORY_LABELS[c], fields: groups.get(c) }));
}

export const columnsDirty = (draft, saved) => !sameJson(draft, saved);
