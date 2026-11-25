// Field types drive formatting (dates in PT, user names, responses). Saved increment configs
// imported from v1 carry only key/label/order/enabled, so the type comes from the server's
// field catalog (GET /api/rfis/attributes), falling back to a key-name guess.

const CATALOG_KEY = "cadm:fieldCatalog";

export function inferType(key) {
  const k = String(key || "");
  if (/[a-z]Date$/.test(k)) return "date"; // dueDate etc.: calendar day
  if (/[a-z]At$/.test(k)) return "datetime"; // createdAt etc.: a moment, shown in PT
  return "string";
}

export function withFieldTypes(fields, catalog) {
  const byKey = new Map((catalog || []).map((f) => [f.key, f.type]));
  return (fields || []).map((f) => ({
    ...f,
    type: byKey.get(f.key) || f.type || inferType(f.key),
  }));
}

export function readCachedCatalog() {
  try {
    const raw = localStorage.getItem(CATALOG_KEY);
    const parsed = raw ? JSON.parse(raw) : null;
    return Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

export function saveCachedCatalog(catalog) {
  try {
    localStorage.setItem(CATALOG_KEY, JSON.stringify(catalog || []));
  } catch {
    /* storage full or blocked: the key-name guess still applies */
  }
}
