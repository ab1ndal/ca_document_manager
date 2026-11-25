import { formatDateTime } from "./dates.js";
import { matchedByLabel, reasonLabel, statusLabel } from "./labels.js";

const EXTRA_COLUMNS = [
  { key: "matchedBy", header: "Matched by", type: "string" },
];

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
  const fieldCols = enabled.map((f) => ({ key: f.key, header: f.label ?? f.key, type: f.type || "string" }));

  const stateCol = { key: "newState", header: "New/Updated", type: "string" };
  const stateLabel = (r) => (r.newState === "new" ? "New" : r.newState === "updated" ? "Updated" : "");
  // Raw enums become the same readable labels the table shows.
  const toRow = (r) => ({
    ...r,
    newState: stateLabel(r),
    status: statusLabel(r.status),
    previousStatus: statusLabel(r.previousStatus),
    matchedBy: matchedByLabel(r.matchedBy),
    reason: reasonLabel(r.reason),
  });

  const included = {
    name: "Included",
    columns: [...fieldCols, ...EXTRA_COLUMNS, stateCol],
    rows: (data?.items || []).map(toRow),
  };
  const sheets = [included];

  const review = data?.review || [];
  if (review.length > 0) {
    sheets.push({
      name: "Needs review",
      columns: [...fieldCols, ...EXTRA_COLUMNS, { key: "reason", header: "Reason", type: "string" }, stateCol],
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
    ["Sync last error", sync.lastError ?? ""],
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
