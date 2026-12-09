// The project's field catalog (GET /api/projects/{id}/fields): which RFI fields exist, their
// display names, formatting types and dropdown options. Pickers, table columns and exports read
// it through these helpers so a raw attribute or option id never reaches the UI. Only an admin's
// hide hides a field: an unnamed one is shown under the server's neutral label ("Unnamed field
// 2") and marked `unnamed` (user rule: hidden info is read as missing info). Without a catalog,
// UUID-keyed saved columns are skipped (no label to show for them).

import { listInternalColumns } from "./api.js";
import { baseType, columnsForView, internalField, isNyaKey } from "./internalColumns.js";
import { DEFAULT_KIND, kindCacheName, kindParam } from "./itemKinds.js";
import { projectKey } from "./viewCache.js";
import { displayFieldName } from "./fieldNames.js";

const CACHE_KIND = "fieldCatalog";
const INTERNAL_KIND = "internal-columns";
// The retired pre-catalog cache of GET /rfis/attributes: removed on the next load.
const OLD_CACHE_KIND = "fieldTypes";

// Same shape as the backend's opaque-id check (fields._UUID): a whole-string UUID, any case.
export const UUID_SOURCE = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const OPAQUE_ID = new RegExp(`^${UUID_SOURCE}$`, "i");

export function isOpaqueId(s) {
  return typeof s === "string" && OPAQUE_ID.test(s);
}

/** Key-name guess for a field whose type is known nowhere else. */
export function inferType(key) {
  const k = String(key || "");
  if (/[a-z]Date$/.test(k)) return "date"; // dueDate etc.: calendar day
  if (/[a-z]At$/.test(k)) return "datetime"; // createdAt etc.: a moment, shown in PT
  return "string";
}

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isVisible = (x) => !x.hidden;

export const UNNAMED_FIELD = "Unnamed field";
export const UNNAMED_OPTION = "Unnamed option";
/** Tooltip / note for a field shown under its neutral label. */
export const NAME_MISSING = "Name missing";
export const NAME_MISSING_HINT =
  "This ACC field has no name yet — an admin can name it in Project setup → Fields.";

const shown = (s) => (typeof s === "string" && s.trim() !== "" && !isOpaqueId(s.trim()) ? s.trim() : null);

/** True when a catalog field or option has no name of its own (shown under a neutral label). */
export const isUnnamed = (x) => x?.unnamed === true || shown(x?.name) === null;

/**
 * What a reader sees for a field: its name (sentence case unless an admin typed it), else the
 * server's neutral label, never an id.
 */
export function fieldLabel(f) {
  const name = shown(f?.name);
  return name !== null ? displayFieldName(name, f?.nameSource) : shown(f?.label) ?? UNNAMED_FIELD;
}

/** What a reader sees for an option: its name, else the server's neutral label, never an id. */
export function optionLabel(o) {
  return shown(o?.name) ?? shown(o?.label) ?? UNNAMED_OPTION;
}

/** A table / export column header: its label, never an id ("Unnamed field" if none is usable). */
export function columnHeader(col) {
  return shown(col?.label) ?? (isOpaqueId(col?.key) || !shown(col?.key) ? UNNAMED_FIELD : col.key);
}

/**
 * The admin warning for the main page ("2 ACC fields have no name yet — name them in Project
 * setup → Fields."), from the catalog's `unnamedFields` count (unnamed, not hidden, ever seen
 * with values; no RFI scan). The setup page's "Fields missing names" list only holds fields
 * with values on stored RFIs today, so the warning points at the whole Fields section, where
 * every unnamed field is listed first; "" when there are none.
 */
export function unnamedFieldsWarning(catalog) {
  const n = catalog?.unnamedFields;
  if (typeof n !== "number" || !Number.isFinite(n) || n < 1) return "";
  return `${n === 1 ? "1 ACC field has" : `${n} ACC fields have`} no name yet — name ${n === 1 ? "it" : "them"} in Project setup → Fields.`;
}

/** GET /fields JSON -> {projectId, version, fields}, or null when the shape is wrong. */
export function normalizeCatalog(raw) {
  if (!isObject(raw)) return null;
  const { projectId, version, fields } = raw;
  if (typeof projectId !== "string" || !projectId) return null;
  if (typeof version !== "number" || !Number.isFinite(version)) return null;
  if (!Array.isArray(fields)) return null;
  const unnamed = raw.unnamedFields;
  return {
    projectId,
    version,
    fields: fields.filter((f) => isObject(f) && typeof f.key === "string" && f.key),
    ...(typeof unnamed === "number" && Number.isFinite(unnamed) ? { unnamedFields: unnamed } : {}),
  };
}

export function readCachedFieldCatalog(projectId, kind = DEFAULT_KIND) {
  try {
    const raw = localStorage.getItem(projectKey(projectId, kindCacheName(CACHE_KIND, kind)));
    const catalog = raw ? normalizeCatalog(JSON.parse(raw)) : null;
    return catalog && catalog.projectId === String(projectId) ? catalog : null;
  } catch {
    return null;
  }
}

/** Keeps the newer version: a slower, older response never replaces a newer cached catalog. */
export function saveCachedFieldCatalog(projectId, catalog, kind = DEFAULT_KIND) {
  const next = normalizeCatalog(catalog);
  if (!next) return;
  try {
    localStorage.removeItem(projectKey(projectId, OLD_CACHE_KIND));
    const current = readCachedFieldCatalog(projectId, kind);
    if (current && current.version > next.version) return;
    localStorage.setItem(projectKey(projectId, kindCacheName(CACHE_KIND, kind)), JSON.stringify(next));
  } catch {
    /* storage full or blocked: the in-memory catalog still applies */
  }
}

/**
 * Fields a user can pick as columns, in catalog order, in the shape ConfigTab renders:
 * [{key, label, type, category, unnamed?, options?: [{key, label}]}]. Every field and option
 * an admin has not hidden; unnamed ones under their neutral label, marked `unnamed: true`.
 */
export function pickerFields(catalog) {
  if (!catalog) return [];
  return catalog.fields.filter(isVisible).map((f) => {
    const out = { key: f.key, label: fieldLabel(f), type: f.type || inferType(f.key), category: f.category };
    if (isUnnamed(f)) out.unnamed = true;
    if (Array.isArray(f.options) && f.options.length) {
      out.options = f.options
        .filter((o) => isObject(o) && isVisible(o))
        .map((o) => ({ key: o.id, label: optionLabel(o) }));
    }
    return out;
  });
}

/**
 * Saved column config -> the columns to show (table and export alike). Keeps saved order and
 * enabled flags; never mutates the input. A saved field the catalog hides (or no longer lists)
 * is left out of the result only, so un-hiding it restores the column.
 * Header: a custom field always shows its catalog label (renames propagate; unnamed ones read
 * "Unnamed field N" and carry `unnamed: true`); a built-in keeps the label the user saved, as
 * typed (only a saved copy of the catalog's own name is shown in sentence case).
 * Without a catalog, UUID-keyed (custom) fields are skipped.
 */
// Built-in column names retired by the two due dates (2.7.0), per kind (`key` -> old default
// name); mirrors backend `conditions.presets.RETIRED_LABELS`. A saved label equal to one was
// never typed by anyone: it shows the catalog's current name.
export const RETIRED_LABELS = {
  rfi: { dueDate: "Due (per ACC)", nyaReviewDue: "NYA review due" },
  submittal: { nyaReviewDue: "NYA review due (business days)", dueDate: "Due date" },
};

export function isRetiredLabel(kind, key, label) {
  const old = RETIRED_LABELS[kind || "rfi"]?.[key];
  return typeof label === "string" && old !== undefined && label.trim() === old;
}

export function resolveColumns(savedFields, catalog) {
  // NYA (`nya:`) columns are resolved by sourceColumns against the project's NYA columns.
  const saved = (Array.isArray(savedFields) ? savedFields : []).filter((f) => !isNyaKey(f?.key));
  if (!catalog) {
    return saved
      .filter((f) => isObject(f) && !isOpaqueId(f.key))
      .map((f) => ({ ...f, type: f.type || inferType(f.key) }));
  }
  const byKey = new Map(catalog.fields.map((f) => [f.key, f]));
  const out = [];
  for (const f of saved) {
    if (!isObject(f)) continue;
    const field = byKey.get(f.key);
    if (!field || !isVisible(field)) continue;
    const custom = field.origin === "custom";
    const saved = shown(f.label);
    // the catalog's own name is shown in sentence case; a label the user typed (differs from
    // it) stays exactly as typed, in the table and the export; a retired default name
    // ("Due (per ACC)") is the catalog's own too
    const own =
      saved !== null &&
      (saved === shown(field.name) || saved === shown(field.label) || isRetiredLabel(catalog.itemKind, f.key, saved));
    const label = custom || saved === null || own ? fieldLabel(field) : saved;
    const col = { ...f, label, type: field.type || f.type || inferType(f.key) };
    if (custom && isUnnamed(field)) col.unnamed = true;
    else delete col.unnamed;
    out.push(col);
  }
  return out;
}

// ---------------------------------------------------------------------------------------------
// Field source: the project's catalog (GET /fields). A source is {catalog} or null (nothing
// loaded and nothing cached: built-ins only, never a raw key).

/**
 * Saved fields with their formatting type filled from a picker list (picker type wins over a
 * stale saved type, then the key-name guess). Keeps every saved field and its label: this is
 * what ConfigTab saves, and what the table shows on a server without the catalog (as before).
 */
export function fillFieldTypes(savedFields, picker) {
  const byKey = new Map((picker || []).map((f) => [f.key, f.type]));
  return (Array.isArray(savedFields) ? savedFields : [])
    .filter(isObject)
    .map((f) => ({ ...f, type: byKey.get(f.key) || f.type || inferType(f.key) }));
}

/** The neutral header of a saved NYA column whose definition isn't known. */
export const NYA_COLUMN = "NYA column";

/**
 * A saved `nya:` column under the internal list (null = not loaded): known and listable on
 * `viewId` -> the table column (current name, `internal` attached); not loaded -> shown by its
 * saved label, read-only (`notLoaded`); archived, another view's or unknown -> null (no table
 * column; Table columns lists it under "Archived NYA columns" and keeps it on save).
 */
export function resolveNyaColumn(saved, internal, viewId) {
  if (!Array.isArray(internal)) {
    const type = baseType(saved.type) ? saved.type : "nya-text";
    return { ...saved, label: shown(saved.label) ?? NYA_COLUMN, type, category: "nya", notLoaded: true, readOnly: true };
  }
  const column = columnsForView(internal, viewId).find((c) => c.key === saved.key);
  if (!column) return null;
  const { label, type, category, internal: def } = internalField(column);
  const col = { ...saved, label, type, category, internal: def };
  delete col.notLoaded;
  delete col.readOnly;
  return col;
}

/** Picker fields of a source: the catalog's, then the NYA columns `viewId` may list. */
export function sourcePickerFields(source, { viewId = null } = {}) {
  const acc = source?.catalog ? pickerFields(source.catalog) : [];
  return [...acc, ...columnsForView(source?.internal, viewId).map(internalField)];
}

/**
 * Columns (table and export alike) of a saved field list under a source (null: built-ins only),
 * in saved order; `nya:` columns resolved against the source's NYA columns for `viewId`.
 */
export function sourceColumns(savedFields, source, { viewId = null } = {}) {
  const saved = Array.isArray(savedFields) ? savedFields : [];
  const acc = resolveColumns(saved, source?.catalog ?? null);
  if (!saved.some((f) => isNyaKey(f?.key))) return acc;
  const accByKey = new Map(acc.map((c) => [c.key, c]));
  const internal = source?.internal ?? null;
  const out = [];
  for (const f of saved) {
    if (!isObject(f)) continue;
    if (isNyaKey(f.key)) {
      const col = resolveNyaColumn(f, internal, viewId);
      if (col) out.push(col);
    } else if (accByKey.has(f.key)) {
      out.push(accByKey.get(f.key));
      accByKey.delete(f.key);
    }
  }
  return out;
}

/**
 * Shown (enabled) saved columns the table leaves out while there is no catalog at all (none
 * loaded, none cached): custom fields are keyed by an ACC id and are never shown unnamed. 0 when
 * a catalog is there.
 */
export function columnsWithoutCatalog(savedFields, source) {
  if (source?.catalog) return 0;
  return (Array.isArray(savedFields) ? savedFields : []).filter(
    (f) => isObject(f) && f.enabled !== false && isOpaqueId(f.key)
  ).length;
}

const customColumns = (n) => `${n} custom ${n === 1 ? "column" : "columns"}`;

/** The page banner while `n` custom columns are left out (GET /fields failed, nothing cached). */
export const catalogMissingText = (n) =>
  `Couldn't load this project's fields, so ${customColumns(n)} ${n === 1 ? "isn't" : "aren't"} shown.`;

/** The export's warning for the same case. */
export const catalogMissingExportText = (n) =>
  `This export leaves out ${customColumns(n)}: this project's fields couldn't be loaded. Retry on the page, then export again.`;

function readCachedInternal(projectId, kind) {
  try {
    const raw = localStorage.getItem(projectKey(projectId, kindCacheName(INTERNAL_KIND, kind)));
    const list = raw ? JSON.parse(raw) : null;
    return Array.isArray(list) ? list.filter((c) => isObject(c) && typeof c.key === "string") : null;
  } catch {
    return null;
  }
}

function saveCachedInternal(projectId, list, kind) {
  try {
    localStorage.setItem(projectKey(projectId, kindCacheName(INTERNAL_KIND, kind)), JSON.stringify(list));
  } catch {
    /* storage full or blocked: the in-memory list still applies */
  }
}

/**
 * The cached source for first paint: {catalog, internal} (either may be null; internal null =
 * NYA columns not loaded), else null. Drops the retired legacy cache.
 */
export function readCachedFieldSource(projectId, kind = DEFAULT_KIND) {
  try {
    localStorage.removeItem(projectKey(projectId, OLD_CACHE_KIND));
  } catch {
    /* storage blocked: nothing cached to drop */
  }
  const catalog = readCachedFieldCatalog(projectId, kind);
  const internal = readCachedInternal(projectId, kind);
  if (!catalog && !internal) return null;
  return { catalog, internal };
}

/**
 * Fetch the project's field catalog (GET /fields) and its NYA columns (GET /internal-columns)
 * side by side, and cache both. A catalog failure (404, a wrong shape, another project's
 * catalog, timeout, offline, 5xx) rejects so the caller keeps its cached source; without one,
 * saved custom columns are skipped. An NYA-columns failure never fails the load: the cached list
 * stays (`internalStale: true`; null when none is cached = not loaded); a 404 (a server without
 * NYA columns) is an empty list.
 * api: the project-scoped wrapper (api.forProject(id)).
 */
export async function loadFieldSource(api, projectId, opts, kind = DEFAULT_KIND) {
  const [fields, internal] = await Promise.allSettled([
    api.get(`/fields?${kindParam(kind)}`, opts),
    listInternalColumns(api, { kind }, opts),
  ]);
  let list;
  if (internal.status === "fulfilled") {
    list = internal.value;
    saveCachedInternal(projectId, list, kind);
  } else {
    list = readCachedInternal(projectId, kind);
  }
  if (fields.status === "rejected") throw fields.reason;
  const catalog = normalizeCatalog(fields.value);
  if (!catalog || catalog.projectId !== String(projectId)) {
    throw new Error("field catalog has an unexpected shape");
  }
  saveCachedFieldCatalog(projectId, catalog, kind);
  return internal.status === "fulfilled"
    ? { catalog, internal: list }
    : { catalog, internal: list, internalStale: true };
}
