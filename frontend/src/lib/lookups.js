// Lookups (GET /api/lookups): ACC user id -> name, location id -> path, custom attribute labels.
// Cached in localStorage so names show at once on the next visit; refreshed in the background.

const CACHE_KEY = "cadm:lookups";

export const EMPTY_LOOKUPS = Object.freeze({ people: {}, locations: {}, options: {}, attributes: {} });

const isMap = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

export function normalizeLookups(raw) {
  const src = isMap(raw) ? raw : {};
  return {
    people: isMap(src.people) ? src.people : {},
    locations: isMap(src.locations) ? src.locations : {},
    options: isMap(src.options) ? src.options : {},
    attributes: isMap(src.attributes) ? src.attributes : {},
  };
}

export function readCachedLookups() {
  try {
    const raw = localStorage.getItem(CACHE_KEY);
    return raw ? normalizeLookups(JSON.parse(raw)) : null;
  } catch {
    return null;
  }
}

export function saveCachedLookups(lookups) {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify(normalizeLookups(lookups)));
  } catch {
    /* storage full or blocked: names still load from the server */
  }
}
