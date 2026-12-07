import { formatDateTime } from "./dates.js";
import { columnHeader } from "./fieldCatalog.js";
import { filterByFlags, flagName, rowFlagDefs, topFlagDef } from "./flags.js";
import { paletteEntry } from "./highlightPalette.js";
import { reasonLabel, statusLabel } from "./labels.js";
import { describeSyncError } from "./setup.js";
import { exportGroupLabel, exportGroupSlug } from "./viewGroups.js";

const safeName = (s) => String(s || "view").replace(/[^A-Za-z0-9_-]+/g, "_");

/**
 * "<prefix>_<view>_<group>_<stamp>.xlsx": the shown group's slug when there is one (conditions
 * mode), else "<prefix>_<view>_<stamp>.xlsx" as before groups. `highlighted`: only the
 * highlighted rows were exported ("..._Highlighted_<stamp>.xlsx").
 */
export function exportFileName(prefix, view, group, stamp, { highlighted = false } = {}) {
  const parts = [
    prefix,
    safeName(view),
    ...(group ? [exportGroupSlug(group)] : []),
    ...(highlighted ? ["Highlighted"] : []),
    stamp,
  ];
  return `${parts.join("_")}.xlsx`;
}

/** The highlight filter as the About sheet says it: "Only rows highlighted: A, B". */
export const highlightedNote = (names) =>
  `Included: only rows highlighted ${(names || []).join(", ") || "Highlight"}. Needs review: every row.`;
// the export menu's line with a highlight filter on
export const HIGHLIGHTED_EXPORT_LINE = "Only the highlighted included rows, with all of Needs review and About";

/**
 * The view data with its Included rows narrowed to those the table's highlight filter shows
 * (`keys`: the chosen highlight keys; a row with any of them). Needs review stays whole (every
 * RFI still to decide is exported; About says so); the About counts are the exported rows. No
 * keys: the data as it is (the whole group).
 */
export function highlightedOnly(data, keys) {
  if (!Array.isArray(keys) || !keys.length || !data) return data;
  const items = filterByFlags(data.items || [], keys);
  const review = data.review || [];
  const rows = [...items, ...review];
  return {
    ...data,
    items,
    review,
    counts: {
      ...(data.counts || {}),
      items: items.length,
      review: review.length,
      new: rows.filter((r) => r?.newState === "new").length,
      updated: rows.filter((r) => r?.newState === "updated").length,
    },
  };
}

const highlightFill = (row, defs) => {
  const top = topFlagDef(row, defs);
  return top ? paletteEntry(top.color).excel : null;
};

/**
 * Build worksheet descriptions for the Excel export.
 * data: view response; fields: [{key,label,type,enabled,order}];
 * meta: {view, q, exportedAt, group, highlights?}; `group` names the shown group in About
 * ("Show: <label>"), absent when the response has no groups; `highlights` (names): the rows were
 * narrowed to these highlights (About "Filtered"). Each sheet: {name, columns:[{header,key,type}], rows}.
 */
export function buildSheets(data, fields, meta = {}) {
  const enabled = (fields || [])
    .filter((f) => f?.enabled)
    .slice()
    .sort((a, b) => Number(a?.order ?? 0) - Number(b?.order ?? 0));
  // NYA columns carry their definition (`internal`): the export writes labels and real dates.
  const fieldCols = enabled.map((f) => ({
    key: f.key,
    header: columnHeader(f),
    type: f.type || "string",
    ...(f.internal ? { internal: f.internal } : {}),
  }));

  const stateCol = { key: "newState", header: "New/Updated", type: "string" };
  // Highlights column whenever the view defines rules (names, never rule keys); its cell is
  // filled with the top-priority rule's colour.
  const flagDefs = Array.isArray(data?.flagDefs) ? data.flagDefs : [];
  const flagCols = flagDefs.length ? [{ key: "__flags", header: "Highlights", type: "string", fillKey: "__flagFill" }] : [];
  const stateLabel = (r) => (r.newState === "new" ? "New" : r.newState === "updated" ? "Updated" : "");
  // Raw enums become the same readable labels the table shows.
  const toRow = (r) => ({
    ...r,
    newState: stateLabel(r),
    status: statusLabel(r.status),
    previousStatus: statusLabel(r.previousStatus),
    reason: reasonLabel(r.reason),
    __flags: rowFlagDefs(r, flagDefs).map((d) => flagName(d)).join(", "),
    __flagFill: highlightFill(r, flagDefs),
  });

  const included = {
    name: "Included",
    columns: [...fieldCols, ...flagCols, stateCol],
    rows: (data?.items || []).map(toRow),
  };
  const sheets = [included];

  const review = data?.review || [];
  if (review.length > 0) {
    sheets.push({
      name: "Needs review",
      columns: [...fieldCols, ...flagCols, { key: "reason", header: "Reason", type: "string" }, stateCol],
      rows: review.map(toRow),
    });
  }

  const sync = data?.sync || {};
  const counts = data?.counts || {};
  const warnings = data?.warnings || [];
  const about = [
    ["View", meta.view ?? data?.view ?? ""],
    ...(meta.group ? [["Show", exportGroupLabel(meta.group)]] : []),
    ...(Array.isArray(meta.highlights) ? [["Filtered", highlightedNote(meta.highlights)]] : []),
    ["Search", meta.q ?? ""],
    ["Exported at", formatDateTime(meta.exportedAt ?? new Date())],
    ["Data generated at", formatDateTime(data?.generatedAt)],
    ["Sync running", sync.running ? "Yes" : "No"],
    ["Last incremental sync", formatDateTime(sync.lastIncrementalSuccessAt)],
    ["Last full sync", formatDateTime(sync.lastFullSuccessAt)],
    ["Sync stale", sync.stale ? "Yes" : "No"],
    ["Sync last error", describeSyncError(sync.lastError) ?? ""],
    ["Included", String(counts.items ?? (data?.items || []).length)],
    ["Needs review", String(counts.review ?? review.length)],
    ["New", String(counts.new ?? 0)],
    ["Updated", String(counts.updated ?? 0)],
    ...warnings.map((w) => ["Warning", String(w)]),
  ];
  sheets.push({
    name: "About",
    columns: [
      { key: "item", header: "Item", type: "string" },
      { key: "value", header: "Value", type: "string" },
    ],
    rows: about.map(([item, value]) => ({ item, value })),
  });
  return sheets;
}
