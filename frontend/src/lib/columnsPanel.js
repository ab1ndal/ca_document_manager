// The Columns panel (and the column lists of Increment settings / Edit views): which columns a
// view lists, which are locked, which Project setup hides, what can be added, who a save
// reaches, and the legacy increment save. Every word the panel shows comes from here.

import { TimeoutError } from "./api.js";
import { UNNAMED_FIELD, fieldLabel, fillFieldTypes, isOpaqueId, sourceColumns, sourcePickerFields } from "./fieldCatalog.js";
import { getDefaultIncrementConfig } from "./fieldDefaults.js";

/** Columns every table keeps: shown with a lock ("Always shown") instead of a Show switch. */
export const REQUIRED_COLUMN_KEYS = new Set(["customIdentifier", "title", "question", "receivedByNyaAt", "respondedByNyaAt", "dueDate"]);

export const ALWAYS_SHOWN = "Always shown";
export const HIDDEN_GROUP = "Hidden for this project";
export const HIDDEN_HINT = "Hidden in Project setup → Fields. Show them there to list them here again.";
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
  other: "Other fields",
};

const sameJson = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

// ------------------------------------------------------------------ who a save reaches

/** Who sees a view's columns, in words (legacy increments are always shared). */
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

/** Required columns shown in `savedColumns`: these get the lock (a required column saved off keeps its switch). */
export function lockedKeys(savedColumns) {
  return new Set(
    (Array.isArray(savedColumns) ? savedColumns : [])
      .filter((c) => c && REQUIRED_COLUMN_KEYS.has(c.key) && c.enabled)
      .map((c) => c.key)
  );
}

const savedLabel = (label) =>
  typeof label === "string" && label.trim() && !isOpaqueId(label.trim()) ? label.trim() : UNNAMED_FIELD;

/**
 * The panel's rows: `listed` = the columns as the table would list them (in order, catalog
 * names, `unnamed` marked, `locked` from `locked`), `hidden` = saved columns whose field
 * Project setup hides ({key, label}), `gone` = saved columns whose field the catalog no longer
 * lists ({key, label}: the saved label, else the neutral "Unnamed field", never an id). Neither
 * is ever dropped silently: both stay in `columns` and are kept on save.
 */
export function columnRows(columns, source, locked) {
  const cols = Array.isArray(columns) ? columns : [];
  const listed = sourceColumns(cols, source).map((c) => ({
    key: c.key,
    label: c.label,
    enabled: !!c.enabled,
    unnamed: c.unnamed === true,
    locked: locked.has(c.key),
  }));
  const hidden = [];
  const gone = [];
  if (source?.catalog) {
    const byKey = new Map(source.catalog.fields.map((f) => [f.key, f]));
    for (const c of cols) {
      if (!c || typeof c !== "object") continue;
      const field = byKey.get(c.key);
      if (field?.hidden) hidden.push({ key: c.key, label: fieldLabel(field) });
      else if (!field) gone.push({ key: c.key, label: savedLabel(c.label) });
    }
  }
  return { listed, hidden, gone };
}

/** Fields that can still be added, grouped: [{category, label, fields}] in CATEGORY_LABELS order. */
export function availableByCategory(columns, source) {
  const have = new Set((Array.isArray(columns) ? columns : []).map((c) => c?.key));
  const groups = new Map();
  for (const f of sourcePickerFields(source)) {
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

// ------------------------------------------------------------------ legacy increment save

/**
 * POST /config/increments body's `configs`: the server copy with this increment's columns
 * replaced (its search term as saved) and every increment's field types filled in.
 */
export function incrementConfigsToSave(serverConfigs, increment, columns, picker) {
  const current = serverConfigs?.[increment] || getDefaultIncrementConfig();
  const merged = { ...(serverConfigs || {}), [increment]: { ...current, searchTerm: current.searchTerm ?? "", fields: columns } };
  return Object.fromEntries(
    Object.entries(merged).map(([inc, cfg]) => [inc, { ...cfg, fields: fillFieldTypes(cfg?.fields, picker) }])
  );
}

/** A failed increment save in words (same as Increment settings). */
export function incrementSaveError(increment, err) {
  return err instanceof TimeoutError
    ? `Couldn't save ${increment}: the server took too long. Your changes are still here; try again.`
    : `Couldn't save ${increment}. Your changes are still here; try again.`;
}
