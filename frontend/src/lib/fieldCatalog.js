// The project's field catalog (GET /api/projects/{id}/fields): which RFI fields exist, their
// display names, formatting types and dropdown options. Pickers, table columns and exports read
// it through these helpers so a raw attribute or option id never reaches the UI: unnamed or
// hidden fields are skipped, and without a catalog UUID-keyed saved columns are skipped too.

import { projectKey } from "./viewCache.js";

const CACHE_KIND = "fieldCatalog";
// The pre-catalog cache of GET /rfis/attributes; still holds that list on servers without
// GET /fields, and is dropped once a catalog is saved.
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
const isNamed = (x) => typeof x?.name === "string" && x.name.trim() !== "";
const isVisible = (x) => isNamed(x) && !x.hidden;

/** GET /fields JSON -> {projectId, version, fields}, or null when the shape is wrong. */
export function normalizeCatalog(raw) {
  if (!isObject(raw)) return null;
  const { projectId, version, fields } = raw;
  if (typeof projectId !== "string" || !projectId) return null;
  if (typeof version !== "number" || !Number.isFinite(version)) return null;
  if (!Array.isArray(fields)) return null;
  return {
    projectId,
    version,
    fields: fields.filter((f) => isObject(f) && typeof f.key === "string" && f.key),
  };
}

export function readCachedFieldCatalog(projectId) {
  try {
    const raw = localStorage.getItem(projectKey(projectId, CACHE_KIND));
    const catalog = raw ? normalizeCatalog(JSON.parse(raw)) : null;
    return catalog && catalog.projectId === String(projectId) ? catalog : null;
  } catch {
    return null;
  }
}

/** Keeps the newer version: a slower, older response never replaces a newer cached catalog. */
export function saveCachedFieldCatalog(projectId, catalog) {
  const next = normalizeCatalog(catalog);
  if (!next) return;
  try {
    localStorage.removeItem(projectKey(projectId, OLD_CACHE_KIND));
    const current = readCachedFieldCatalog(projectId);
    if (current && current.version > next.version) return;
    localStorage.setItem(projectKey(projectId, CACHE_KIND), JSON.stringify(next));
  } catch {
    /* storage full or blocked: the in-memory catalog still applies */
  }
}

/**
 * Fields a user can pick as columns, in catalog order, in the shape ConfigTab renders:
 * [{key, label, type, category, options?: [{key, label}]}]. Visible fields only (named and not
 * hidden); options only when named and not hidden.
 */
export function pickerFields(catalog) {
  if (!catalog) return [];
  return catalog.fields.filter(isVisible).map((f) => {
    const out = { key: f.key, label: f.name, type: f.type || inferType(f.key), category: f.category };
    if (Array.isArray(f.options) && f.options.length) {
      out.options = f.options
        .filter((o) => isObject(o) && isVisible(o))
        .map((o) => ({ key: o.id, label: o.name }));
    }
    return out;
  });
}

/**
 * Saved column config -> the columns to show (table and export alike). Keeps saved order and
 * enabled flags; never mutates the input. A saved field the catalog does not list as visible is
 * left out of the result only, so un-hiding or naming it restores the column.
 * Header: a custom field always shows its catalog name (renames propagate); a built-in keeps the
 * label the user saved. Without a catalog, UUID-keyed (custom) fields are skipped.
 */
export function resolveColumns(savedFields, catalog) {
  const saved = Array.isArray(savedFields) ? savedFields : [];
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
    const label = field.origin === "custom" ? field.name : f.label || field.name;
    out.push({ ...f, label, type: field.type || f.type || inferType(f.key) });
  }
  return out;
}

// ---------------------------------------------------------------------------------------------
// Field source: the catalog when the server has GET /fields, else today's picker list
// (GET /rfis/attributes; servers without the catalog routes). A source is {catalog}, {legacy}
// or null (nothing loaded and nothing cached: built-ins only, never a raw key).

const isLabel = (s) => typeof s === "string" && s.trim() !== "" && !isOpaqueId(s.trim());

/**
 * Today's /rfis/attributes list -> picker fields ({key, label, type, category, options?}).
 * Entries without a human label (or with an id as their label) are left out.
 */
export function legacyPickerFields(list) {
  if (!Array.isArray(list)) return [];
  return list
    .filter((a) => isObject(a) && typeof a.key === "string" && a.key && isLabel(a.label))
    .map((a) => {
      const out = { key: a.key, label: a.label, type: a.type || inferType(a.key), category: a.category };
      if (Array.isArray(a.options) && a.options.length) {
        out.options = a.options
          .filter((o) => isObject(o) && isLabel(o.label))
          .map((o) => ({ key: o.key, label: o.label }));
      }
      return out;
    });
}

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

/** Picker fields of a source. */
export function sourcePickerFields(source) {
  if (source?.catalog) return pickerFields(source.catalog);
  if (source?.legacy) return legacyPickerFields(source.legacy);
  return [];
}

/**
 * Columns (table and export alike) of a saved field list under a source. Legacy: every saved
 * field with its saved label (today's behaviour), except one whose header would be an id.
 */
export function sourceColumns(savedFields, source) {
  if (source?.catalog) return resolveColumns(savedFields, source.catalog);
  if (source?.legacy) {
    return fillFieldTypes(savedFields, legacyPickerFields(source.legacy)).filter((f) =>
      f.label == null ? !isOpaqueId(f.key) : isLabel(f.label)
    );
  }
  return resolveColumns(savedFields, null);
}

function readCachedLegacyFields(projectId) {
  try {
    const raw = localStorage.getItem(projectKey(projectId, OLD_CACHE_KIND));
    const parsed = raw ? JSON.parse(raw) : null;
    return Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function saveCachedLegacyFields(projectId, list) {
  try {
    localStorage.setItem(projectKey(projectId, OLD_CACHE_KIND), JSON.stringify(list));
  } catch {
    /* storage full or blocked: the in-memory list still applies */
  }
}

/** The cached source for first paint: a cached catalog, else a cached legacy list, else null. */
export function readCachedFieldSource(projectId) {
  const catalog = readCachedFieldCatalog(projectId);
  if (catalog) return { catalog };
  const legacy = readCachedLegacyFields(projectId);
  return legacy ? { legacy } : null;
}

/**
 * Fetch the project's fields and cache them: GET /fields, or today's GET /rfis/attributes when
 * the server has no such route (404) or answers with a wrong shape. Other errors (timeout,
 * offline, 5xx) reject so the caller keeps its cached source.
 * api: the project-scoped wrapper (api.forProject(id)).
 */
export async function loadFieldSource(api, projectId, opts) {
  let catalog = null;
  try {
    catalog = normalizeCatalog(await api.get("/fields?kind=rfi", opts));
  } catch (err) {
    if (err?.status !== 404) throw err;
  }
  if (catalog && catalog.projectId === String(projectId)) {
    saveCachedFieldCatalog(projectId, catalog);
    return { catalog };
  }
  const res = await api.get("/rfis/attributes", opts);
  const list = Array.isArray(res) ? res : res?.attributes;
  if (!Array.isArray(list)) throw new Error("field list has an unexpected shape");
  saveCachedLegacyFields(projectId, list);
  return { legacy: list };
}
