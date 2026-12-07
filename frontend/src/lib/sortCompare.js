// Table sort by the value a cell shows (names, not ACC ids): case-insensitive, natural numbers
// ("RFI 9" before "RFI 10"), dates by time, numbers numerically, blanks last in both directions.
// The comparators follow AG Grid's signature (valueA, valueB, nodeA, nodeB, isDescending).
import { formatCell } from "./cellFormat.js";

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

const fieldType = (field) => String(field?.type || "string").toLowerCase();
const isBlankText = (s) => s === undefined || s === null || s === "" || s === "-";

const toTime = (v) => {
  if (v === undefined || v === null || v === "") return null;
  const t = new Date(v).getTime();
  return Number.isNaN(t) ? null : t;
};

/** Latest response time (updatedAt or createdAt) of a responses array; null when none. */
export function latestResponseTime(value) {
  if (!Array.isArray(value)) return null;
  let best = null;
  for (const r of value) {
    for (const t of [toTime(r?.updatedAt), toTime(r?.createdAt)]) {
      if (t !== null && (best === null || t > best)) best = t;
    }
  }
  return best;
}

/** A party list's sort key: its first name, folded (lower case, trimmed); null when none. */
export function firstPartyName(value) {
  const first = Array.isArray(value) ? value.find((p) => p && typeof p === "object" && p.name) : null;
  const name = String(first?.name ?? "").trim().toLowerCase();
  return name || null;
}

/**
 * Sort key of a raw value: a number (dates, numbers, booleans, responses), a display string
 * (everything else), or null (blank: sorts last).
 */
export function sortKey(value, field, lookups) {
  const t = fieldType(field);
  if (t === "array[object]") return latestResponseTime(value);
  if (t === "partylist") return firstPartyName(value);
  if (value === undefined || value === null || value === "") return null;
  if (t === "date" || t === "datetime") {
    const time = toTime(value);
    if (time !== null) return time;
  } else if (t === "number" || t === "int") {
    const n = Number(value);
    if (Number.isFinite(n)) return n;
    return null;
  } else if (t === "boolean") {
    return value ? 1 : 0;
  }
  const text = formatCell(value, field, lookups);
  return isBlankText(text) ? null : text;
}

/** Compare two sort keys; blanks last whichever the direction (AG Grid inverts for descending). */
export function compareKeys(a, b, isDescending = false) {
  const blankA = a === null;
  const blankB = b === null;
  if (blankA || blankB) {
    if (blankA && blankB) return 0;
    const last = blankA ? 1 : -1;
    return isDescending ? -last : last;
  }
  const numA = typeof a === "number";
  const numB = typeof b === "number";
  if (numA && numB) return a - b;
  if (numA !== numB) return numA ? -1 : 1; // mixed (e.g. an unparsable date): numbers first
  return collator.compare(a, b);
}

/**
 * Comparator over a key function, caching keys per raw value (primitives) or per object for one
 * sort pass and beyond: recreate it when the inputs of `toKey` (e.g. lookups) change.
 */
export function makeKeyComparator(toKey) {
  const prim = new Map();
  const objs = new WeakMap();
  const key = (v) => {
    const isObj = v !== null && typeof v === "object";
    const cache = isObj ? objs : prim;
    if (cache.has(v)) return cache.get(v);
    const k = toKey(v);
    cache.set(v, k);
    return k;
  };
  return (valueA, valueB, _nodeA, _nodeB, isDescending) => compareKeys(key(valueA), key(valueB), !!isDescending);
}

/** Comparator for a field column: compares what `formatCell(v, field, lookups)` shows. */
export const makeFieldComparator = (field, lookups) => makeKeyComparator((v) => sortKey(v, field, lookups));

/** Comparator over a column's shown text (`toText(value)`); "" and "-" are blanks. */
export const makeTextComparator = (toText = (v) => v) =>
  makeKeyComparator((v) => {
    const s = toText(v);
    return isBlankText(s) ? null : String(s);
  });
