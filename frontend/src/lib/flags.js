// Row flags (server-computed `flags: [key]` per row, `flagDefs: [{key,label,color,active}]` per
// view). Pure helpers shared by the table, the header filter chips and the Excel export.

import { paletteEntry } from "./highlightPalette.js";

const asDefs = (defs) => (Array.isArray(defs) ? defs.filter((d) => d && d.key) : []);

/** Active definitions only (inactive rules flag nothing yet). */
export function activeFlagDefs(defs) {
  return asDefs(defs).filter((d) => d.active);
}

/** Shown name of a definition; an unlabeled one reads "Highlight" (table, chips and export). */
export const flagName = (def) => def?.label || "Highlight";

/** Chip model for a definition: name plus its palette entry (chip colours, marker, colour name). */
export const flagChip = (def) => ({ key: def.key, name: flagName(def), color: paletteEntry(def.color) });

/** The row's active definitions, in definition (= priority) order; unknown keys are skipped. */
export function rowFlagDefs(row, defs) {
  const keys = new Set(Array.isArray(row?.flags) ? row.flags : []);
  return activeFlagDefs(defs).filter((d) => keys.has(d.key));
}

/** Highest-priority definition the row carries, or null. */
export const topFlagDef = (row, defs) => rowFlagDefs(row, defs)[0] || null;

export const isFlagged = (row) => Array.isArray(row?.flags) && row.flags.length > 0;

/** {key: number of rows carrying it} for every definition. */
export function flagCounts(rows, defs) {
  const counts = Object.fromEntries(asDefs(defs).map((d) => [d.key, 0]));
  for (const r of rows || []) {
    for (const k of Array.isArray(r?.flags) ? r.flags : []) {
      if (k in counts) counts[k] += 1;
    }
  }
  return counts;
}

/** Rows carrying any of the `selected` flag keys; all rows when nothing is selected. */
export function filterByFlags(rows, selected) {
  const want = new Set(selected || []);
  if (want.size === 0) return rows || [];
  return (rows || []).filter((r) => (Array.isArray(r?.flags) ? r.flags : []).some((k) => want.has(k)));
}

/** Toggle one key in a selection list (returns a new list). */
export function toggleFlag(selected, key) {
  const cur = selected || [];
  return cur.includes(key) ? cur.filter((k) => k !== key) : [...cur, key];
}
