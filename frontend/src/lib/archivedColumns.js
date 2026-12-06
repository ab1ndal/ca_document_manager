// Project setup -> "Archived NYA columns": words and pure helpers (no React, no fetch).
import { formatDateTime } from "./dates.js";
import { NYA_DATE_FORMAT } from "./exportWorkbook.js";
import { TYPE_WORDS, formatInternalForExport } from "./internalColumns.js";

export const RESTORE_HELP =
  "Restoring a column brings its values back to every cell that had one. Values are never deleted while a column is archived.";
export const ORPHANED_HELP =
  "Their view was deleted. Archive them to keep the values here; export them any time.";
export const EMPTY_TEXT = "No archived NYA columns.";
export const VIEW_GONE_REASON = "Its view was deleted";
export const LOAD_FAILED = "Archived NYA columns couldn't be loaded.";

const viewGone = (c) => c.scope === "view" && !c.viewName;

/** Where a column lives, in words: "View: INC 3", "View deleted" or "Whole project". */
export function scopeWords(c) {
  if (c.scope !== "view") return "Whole project";
  return c.viewName ? `View: ${c.viewName}` : "View deleted";
}

/** Why Restore is off (null = allowed). A deleted or recreated view never comes back. */
export const restoreBlock = (c) => (viewGone(c) ? VIEW_GONE_REASON : null);

export const valueCountText = (n) => {
  const k = Number(n) || 0;
  return k === 1 ? "1 value" : `${k.toLocaleString("en-US")} values`;
};

/** "Text · View: INC 3 · 12 values". */
export const columnFacts = (c) =>
  [TYPE_WORDS[c.type] ?? "NYA column", scopeWords(c), valueCountText(c.valueCount)].join(" · ");

/** "Archived by Ann Lee, 12/03/2026 9:14 AM PT" (the parts that are known). */
export function archivedWords(c) {
  const when = c.archivedAt ? formatDateTime(c.archivedAt) : "";
  if (c.archivedBy && when) return `Archived by ${c.archivedBy}, ${when}`;
  if (c.archivedBy) return `Archived by ${c.archivedBy}`;
  return when ? `Archived ${when}` : "Archived";
}

/** ?all=1 listing -> {archived, orphaned} (orphaned = view gone, not archived), by name. */
export function splitColumns(columns) {
  const byName = (a, b) => String(a.name).localeCompare(String(b.name), "en", { sensitivity: "base" });
  const list = Array.isArray(columns) ? columns : [];
  return {
    archived: list.filter((c) => c.archivedAt).sort(byName),
    orphaned: list.filter((c) => !c.archivedAt && (c.orphaned || viewGone(c))).sort(byName),
  };
}

/** A failed restore / archive / rename in words (never a code). */
export function actionErrorText(err) {
  const code = err?.body?.error;
  if (code === "duplicate_name") {
    const name = err.body?.name;
    return name ? `Rename it first: another column is called ${name}.` : "Rename it first: another column has this name.";
  }
  if (code === "view_missing") return `${VIEW_GONE_REASON}, so the column can't come back. Export its values instead.`;
  if (code === "view_not_shared") return "Its view is no longer shared, so the column can't come back. Export its values instead.";
  if (code === "too_many_columns") return "Its view already has the most NYA columns it can hold. Archive another one first.";
  if (code === "conflict" || code === "stale_internal_column") return "Someone changed this column meanwhile. The list was reloaded; try again.";
  return "That didn't work. Try again.";
}

export const EXPORT_HEADERS = ["RFI", "Title", "View", "Value", "Changed by", "Changed at"];

/** Export file name: "NYA column - Engr.xlsx" (characters Windows refuses removed). */
export function exportFileName(name) {
  const clean = String(name ?? "").replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim();
  return `NYA column - ${clean || "values"}.xlsx`;
}

/** GET /values answer -> sheet rows (labels, never ids; NYA dates as real dates). */
export function exportRows(column, values) {
  const viewWord = column?.scope === "view" ? null : "Whole project";
  return (Array.isArray(values) ? values : []).map((v) => [
    v.rfiNumber || "-",
    v.title || "-",
    v.viewName || viewWord || "View deleted",
    column?.type === "date" ? formatInternalForExport(column, v.value) : v.display ?? formatInternalForExport(column, v.value),
    v.updatedBy || "-",
    v.updatedAt ? formatDateTime(v.updatedAt) : "-",
  ]);
}

/** One-sheet workbook of a column's values. */
export function buildValuesWorkbook(ExcelJS, column, values) {
  const wb = new ExcelJS.Workbook();
  const ws = wb.addWorksheet("Values");
  ws.addRow(EXPORT_HEADERS).font = { bold: true };
  for (const row of exportRows(column, values)) ws.addRow(row);
  ws.views = [{ state: "frozen", ySplit: 1 }];
  const widths = [12, 48, 22, 40, 22, 22];
  widths.forEach((w, i) => (ws.getColumn(i + 1).width = w));
  if (column?.type === "date") ws.getColumn(4).numFmt = NYA_DATE_FORMAT;
  if (column?.type === "notes") ws.getColumn(4).alignment = { wrapText: true, vertical: "top" };
  return wb;
}
