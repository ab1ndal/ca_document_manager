// "Export for INC 3 log": rows for the team's master sheet (RFIs tab), in its column order.
// The server derives each row (`inc3Log` field of GET /api/views/{view}?fields=inc3Log); this
// module only orders columns and turns "YYYY-MM-DD" dates into real dates for Excel.

import { formatFileStamp } from "./dates.js";
import { exportFileName } from "./exportSheets.js";
import { exportGroupLabel } from "./viewGroups.js";
import { rowsRequestUrl } from "./views.js";

export const INC3_LOG_COLUMNS = [
  "Hot RFIs",
  "RFI Number",
  "Description",
  "Detail Ref",
  "SEQ",
  "Trade Partner",
  "RFI Rec'd",
  "Due (+7 days)",
  "Due (ACC)",
  "Returned",
  "Days Held",
  "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)",
  "Response",
  "Engr",
  "SSK#",
  "version",
  "Addl Notes",
  "Drawing / Spec Impact",
  "INFO/NMA/ACD/RFI",
  "CCD #",
  "NMA/ACD #",
];

export const INC3_LOG_DATE_COLUMNS = new Set(["RFI Rec'd", "Due (+7 days)", "Due (ACC)", "Returned"]);
export const INC3_LOG_DATE_FORMAT = "mm/dd/yyyy";
export const INC3_LOG_FIELD = "inc3Log";

const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** "2026-03-02" -> Date at UTC midnight (Excel stores the calendar day); otherwise null. */
export function toExcelDate(value) {
  const m = typeof value === "string" ? DATE_ONLY.exec(value) : null;
  if (!m) return null;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return Number.isNaN(d.getTime()) || d.getUTCDate() !== Number(m[3]) ? null : d;
}

const empty = (v) => v === undefined || v === null || v === "";

/**
 * Sheet rows from view rows: [{values: [...per column], suggested: Set(column)}], sorted by RFI
 * number (numeric, revisions after their base). Rows without an `inc3Log` are skipped.
 */
export function buildInc3LogRows(rows) {
  const out = [];
  for (const r of rows || []) {
    const log = r?.[INC3_LOG_FIELD];
    if (!log || typeof log !== "object") continue;
    const values = INC3_LOG_COLUMNS.map((col) => {
      const v = log[col];
      if (empty(v)) return null;
      if (INC3_LOG_DATE_COLUMNS.has(col)) return toExcelDate(v);
      if (col === "Days Held") return Number.isFinite(Number(v)) ? Number(v) : null;
      return String(v);
    });
    out.push({ values, suggested: new Set(Array.isArray(log._suggested) ? log._suggested : []) });
  }
  const num = (row) => {
    const n = parseFloat(row.values[1] ?? "");
    return Number.isNaN(n) ? Infinity : n;
  };
  return out.sort((a, b) => num(a) - num(b) || String(a.values[1]).localeCompare(String(b.values[1])));
}

const SUGGESTED_NOTE = "Suggested from the response text — please check.";

/**
 * Columns the server left blank because the project has no single custom field with the name
 * the log reads (row `_blank`: column -> why), in sheet order: Map(column -> why).
 */
export function blankInc3LogColumns(rows) {
  const found = new Map();
  for (const r of rows || []) {
    const blank = r?.[INC3_LOG_FIELD]?._blank;
    if (!blank || typeof blank !== "object") continue;
    for (const [col, why] of Object.entries(blank)) {
      if (!found.has(col)) found.set(col, String(why));
    }
  }
  return new Map(INC3_LOG_COLUMNS.filter((c) => found.has(c)).map((c) => [c, found.get(c)]));
}

/** The warning for blank columns ("" when none): columns grouped by reason. */
export function blankColumnsMessage(blank) {
  if (!blank || !blank.size) return "";
  const byWhy = new Map();
  for (const [col, why] of blank) byWhy.set(why, [...(byWhy.get(why) || []), col]);
  const parts = [...byWhy].map(([why, cols]) => `${cols.join(", ")} (${why})`);
  return `Left blank in the INC 3 log: ${parts.join("; ")}.`;
}

/**
 * The team's master-sheet layout: exact headers/order, real dates, suggested cells italic.
 * `group` (conditions mode) is named in the workbook's subject ("Show: Closed"); the RFIs
 * sheet's header row stays the master sheet's so the rows paste as they are.
 */
export function buildInc3LogWorkbook(ExcelJS, rows, exportedAt, { group, blank } = {}) {
  const wb = new ExcelJS.Workbook();
  wb.creator = "CA Document Manager";
  wb.created = exportedAt;
  if (group) wb.subject = `Show: ${exportGroupLabel(group)}`;
  const ws = wb.addWorksheet("RFIs", { views: [{ state: "frozen", ySplit: 1 }] });
  ws.columns = INC3_LOG_COLUMNS.map((header) => ({
    header,
    key: header,
    width: header === "Response" || header === "Description" ? 60 : INC3_LOG_DATE_COLUMNS.has(header) ? 13 : 16,
  }));
  ws.getRow(1).font = { bold: true };
  // a column left blank says why on its header (the header text stays the master sheet's)
  INC3_LOG_COLUMNS.forEach((col, i) => {
    if (blank?.has(col)) ws.getRow(1).getCell(i + 1).note = `Left blank: ${blank.get(col)}.`;
  });
  for (const r of rows) {
    const row = ws.addRow(r.values);
    INC3_LOG_COLUMNS.forEach((col, i) => {
      const cell = row.getCell(i + 1);
      if (INC3_LOG_DATE_COLUMNS.has(col) && r.values[i]) cell.numFmt = INC3_LOG_DATE_FORMAT;
      if (r.suggested.has(col) && r.values[i]) {
        cell.font = { italic: true, color: { argb: "FF9A3412" } };
        cell.note = SUGGESTED_NOTE;
      }
    });
  }
  return wb;
}

const INC3_TIMEOUT_MS = 15000;

/**
 * The view's rows with the server-derived `inc3Log` field, from the same endpoint as the shown
 * list (a saved view's rows by id, else the increment by name) and for the shown group.
 */
export async function fetchInc3LogRows(api, { view, viewId, byId = false, q = "", group = null }) {
  const url = rowsRequestUrl({ view: byId ? viewId || view : view, q, fieldKeys: [INC3_LOG_FIELD], byId, group });
  const res = await api.get(url, { timeoutMs: INC3_TIMEOUT_MS });
  return res?.items || [];
}

/**
 * The INC 3 log export of the shown view and group: fresh rows from the server (by id for a
 * saved view), the workbook, then `save(buffer, fileName)`. Returns the rows exported (0 =
 * nothing to export, nothing saved). `loadExcel`: resolves to the ExcelJS module. `warn`:
 * called with the message when columns were left blank (a field the log reads is missing).
 */
export async function exportInc3Log({ api, data, meta, group = null, loadExcel, save, now = () => new Date(), warn }) {
  const view = meta?.byId ? meta?.view : data?.view || meta?.view;
  const [items, { default: ExcelJS }] = await Promise.all([
    fetchInc3LogRows(api, { view, viewId: meta?.viewId, byId: !!meta?.byId, q: meta?.q || "", group }),
    loadExcel(),
  ]);
  const rows = buildInc3LogRows(items);
  if (!rows.length) return 0;
  const exportedAt = now();
  const blank = blankInc3LogColumns(items);
  const wb = buildInc3LogWorkbook(ExcelJS, rows, exportedAt, { group, blank });
  save(await wb.xlsx.writeBuffer(), exportFileName("INC3_Log", view, group, formatFileStamp(exportedAt)));
  if (blank.size) warn?.(blankColumnsMessage(blank));
  return rows.length;
}
