// "Export for INC 3 log": rows for the team's master sheet (RFIs tab), in its column order.
// The server derives each row (`inc3Log` field of GET /api/views/{view}?fields=inc3Log); this
// module only orders columns and turns "YYYY-MM-DD" dates into real dates for Excel.

import { formatDate, formatFileStamp } from "./dates.js";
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
    const rounds = Number(log._rounds);
    out.push({
      values,
      suggested: new Set(Array.isArray(log._suggested) ? log._suggested : []),
      // one row per RFI: an RFI NYA answered more than once, or back with NYA for a new round,
      // says so on its RFI Number cell (never silent)
      rounds: Number.isFinite(rounds) ? rounds : null,
      roundsNote: rounds > 1 && log._roundsNote ? String(log._roundsNote) : null,
      backSince: r._backWithNya ? formatDate(r._backWithNya) : null,
    });
  }
  const num = (row) => {
    const n = parseFloat(row.values[1] ?? "");
    return Number.isNaN(n) ? Infinity : n;
  };
  return out.sort((a, b) => num(a) - num(b) || String(a.values[1]).localeCompare(String(b.values[1])));
}

const SUGGESTED_NOTE = "Suggested from the response text — please check.";
const NUMBER_COLUMN = "RFI Number";

const backNote = (since) =>
  `Back with NYA since ${since}; a new round is open. Team columns may still describe the earlier round.`;

/** The RFI Number cell's note of a row ("" when it is a plain one-round row). */
export function roundsCellNote(row) {
  return [row.roundsNote, row.backSince ? backNote(row.backSince) : null].filter(Boolean).join("\n");
}

/**
 * RFIs whose one row stands for several rounds: {answered: [numbers], back: [numbers]}, sorted
 * by RFI number as the sheet is.
 */
export function roundsSummary(rows) {
  const number = (r) => r.values[INC3_LOG_COLUMNS.indexOf(NUMBER_COLUMN)];
  return {
    answered: (rows || []).filter((r) => r.rounds > 1).map(number),
    back: (rows || []).filter((r) => r.backSince).map(number),
  };
}

/** The RFI Number header note ("" when no RFI has more than one round). */
export function roundsHeaderNote({ answered, back }) {
  if (!answered.length && !back.length) return "";
  const parts = ["One row per RFI."];
  if (answered.length) parts.push(`RFIs NYA answered more than once: ${answered.join(", ")}.`);
  if (back.length) {
    parts.push(`Back with NYA (round open): ${back.join(", ")}.`);
    parts.push("An RFI already back with NYA when the project was first synced is not flagged.");
  }
  return parts.join("\n");
}

/** The success toast's words for the rounds ("" when none). */
export function roundsToastText({ answered, back }) {
  const parts = [];
  if (answered.length) {
    parts.push(`${answered.length} ${answered.length === 1 ? "RFI was" : "RFIs were"} answered more than once; see the RFI Number note.`);
  }
  if (back.length) parts.push(`${back.length} ${back.length === 1 ? "RFI is" : "RFIs are"} back with NYA for a new round.`);
  return parts.join(" ");
}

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
export function buildInc3LogWorkbook(ExcelJS, rows, exportedAt, { group, blank, rounds } = {}) {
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
  const header = rounds ? roundsHeaderNote(rounds) : "";
  if (header) ws.getRow(1).getCell(INC3_LOG_COLUMNS.indexOf(NUMBER_COLUMN) + 1).note = header;
  for (const r of rows) {
    const row = ws.addRow(r.values);
    INC3_LOG_COLUMNS.forEach((col, i) => {
      const cell = row.getCell(i + 1);
      if (INC3_LOG_DATE_COLUMNS.has(col) && r.values[i]) cell.numFmt = INC3_LOG_DATE_FORMAT;
      if (r.suggested.has(col) && r.values[i]) {
        cell.font = { italic: true, color: { argb: "FF9A3412" } };
        cell.note = SUGGESTED_NOTE;
      }
      if (col === NUMBER_COLUMN) {
        const note = roundsCellNote(r);
        if (note) {
          cell.font = { bold: true };
          cell.note = note;
        }
      }
    });
  }
  return wb;
}

const INC3_TIMEOUT_MS = 15000;

/**
 * The view's rows with the server-derived `inc3Log` field, from the same endpoint as the shown
 * list (the saved view's rows by id) and for the shown group.
 */
export async function fetchInc3LogRows(api, { viewId, q = "", group = null }) {
  const url = rowsRequestUrl({ view: viewId, q, fieldKeys: [INC3_LOG_FIELD], group });
  const res = await api.get(url, { timeoutMs: INC3_TIMEOUT_MS });
  return res?.items || [];
}

/**
 * The INC 3 log export of the shown view and group: fresh rows from the server (by the view's
 * id), the workbook, then `save(buffer, fileName)`. Returns the rows exported (0 =
 * nothing to export, nothing saved). `loadExcel`: resolves to the ExcelJS module. `warn`:
 * called with the message when columns were left blank (a field the log reads is missing).
 */
export async function exportInc3Log({ api, data, meta, group = null, loadExcel, save, now = () => new Date(), warn, notice }) {
  const view = meta?.view || data?.view || "";
  const [items, { default: ExcelJS }] = await Promise.all([
    fetchInc3LogRows(api, { viewId: meta?.viewId, q: meta?.q || "", group }),
    loadExcel(),
  ]);
  const rows = buildInc3LogRows(items);
  if (!rows.length) return 0;
  const exportedAt = now();
  const blank = blankInc3LogColumns(items);
  const rounds = roundsSummary(rows);
  const wb = buildInc3LogWorkbook(ExcelJS, rows, exportedAt, { group, blank, rounds });
  save(await wb.xlsx.writeBuffer(), exportFileName("INC3_Log", view, group, formatFileStamp(exportedAt)));
  if (blank.size) warn?.(blankColumnsMessage(blank));
  const said = roundsToastText(rounds);
  if (said) notice?.(`INC 3 log exported. ${said}`);
  return rows.length;
}
