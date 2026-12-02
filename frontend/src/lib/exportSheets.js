import { formatDateTime } from "./dates.js";
import { columnHeader } from "./fieldCatalog.js";
import { flagName, rowFlagDefs, topFlagDef } from "./flags.js";
import { paletteEntry } from "./highlightPalette.js";
import { reasonLabel, statusLabel } from "./labels.js";
import { describeSyncError } from "./setup.js";

const highlightFill = (row, defs) => {
  const top = topFlagDef(row, defs);
  return top ? paletteEntry(top.color).excel : null;
};

/**
 * Build worksheet descriptions for the Excel export.
 * data: view response; fields: [{key,label,type,enabled,order}];
 * meta: {view, q, exportedAt}. Each sheet: {name, columns:[{header,key,type}], rows}.
 */
export function buildSheets(data, fields, meta = {}) {
  const enabled = (fields || [])
    .filter((f) => f?.enabled)
    .slice()
    .sort((a, b) => Number(a?.order ?? 0) - Number(b?.order ?? 0));
  const fieldCols = enabled.map((f) => ({ key: f.key, header: columnHeader(f), type: f.type || "string" }));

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
