// The project's field catalog (GET /api/projects/{id}/fields): which RFI fields exist, their
// display names, formatting types and dropdown options. Pickers, table columns and exports read
// it through these helpers so a raw attribute or option id never reaches the UI: unnamed or
// hidden fields are skipped, and without a catalog UUID-keyed saved columns are skipped too.

import { projectKey } from "./viewCache.js";

const CACHE_KIND = "fieldCatalog";
const OLD_CACHE_KIND = "fieldTypes"; // the pre-catalog type cache (lib/fieldTypes.js)

// Same shape as the backend's opaque-id check (fields._UUID): a whole-string UUID, any case.
const OPAQUE_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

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
