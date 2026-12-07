// "Export for Submittals log": the shown submittal view's rows in the team's Submittals sheet
// (UCSF's INC 3 log, header row 7), in its column order, so the rows paste as they are. The
// server sends the submittal rows (number, dates, response, NYA columns); this module orders the
// columns, works out "Due (+N days)" as the sheet's formula does, and says every blank it
// leaves (header notes + a warning), never filling one from another value.

import { formatFileStamp } from "./dates.js";
import { exportFileName } from "./exportSheets.js";
import { exportGroupLabel } from "./viewGroups.js";
import { rowsRequestUrl } from "./views.js";
import { layoutNotes, mappedKeys, teamCellValue, toExcelDate } from "./inc3LogExport.js";

export const SUBMITTAL_LOG_HEADERS = Object.freeze([
  "Submittal No.", "Spec No.", "version", "Priority", "Description", "Rec'd",
  "Due (+21 days)", "Due (ACC)", "Returned", "Days Held", "Approval Response", "Addl Notes",
  "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD",
]);
export const DEFAULT_REVIEW_DAYS = 21;
const DUE_HEADER = /^Due \(\+\d+ days\)$/;
const DATE_FORMAT = "mm/dd/yyyy";
// the submittal row keys the log reads (asked from the server with the mapped NYA columns)
export const SUBMITTAL_LOG_FIELDS = Object.freeze([
  "number", "specSection", "revision", "priority", "title", "receivedByNyaAt",
  "respondedByNyaAt", "daysHeld", "nyaDueDate", "response",
]);
const NO_NYA_TASK = "no open NYA review task in ACC";
const NO_NUMBER = "no number in ACC yet";
const OVERDUE = "OVERDUE";

const empty = (v) => v === undefined || v === null || v === "";
const pacificDayFmt = new Intl.DateTimeFormat("en-CA", {
  timeZone: "America/Los_Angeles", year: "numeric", month: "2-digit", day: "2-digit",
});

/** "YYYY-MM-DD" of a time in Pacific time ("2026-11-02T17:00:00Z" -> "2026-11-02"); null when unusable. */
export function pacificDay(value) {
  if (empty(value)) return null;
  if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : pacificDayFmt.format(d);
}

const reviewDaysOf = (layout) => {
  const n = Number(layout?.reviewDays);
  return Number.isInteger(n) && n >= 1 && n <= 90 ? n : DEFAULT_REVIEW_DAYS;
};

/** The sheet's headers, "Due (+N days)" with the project's review days. */
export function submittalLogHeaders(layout) {
  const headers = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const n = reviewDaysOf(layout);
  return headers.map((h) => (DUE_HEADER.test(h) ? `Due (+${n} days)` : h));
}

const addDays = (date, n) => new Date(date.getTime() + n * 86_400_000);

/**
 * Sheet rows from submittal view rows: [{values: [...per header], _blank: {header: why},
 * number}], in the rows' order. `today`: the Pacific date ("YYYY-MM-DD") the "OVERDUE" check
 * uses (the sheet's `TODAY()`); `layout.mapping` fills the team columns from the view's NYA
 * columns (`columns`, by key).
 */
export function buildSubmittalLogRows(rows, { layout = null, columns = null, today, people = undefined } = {}) {
  const sourceHeaders = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const team = new Set([...(layout?.team || []), ...(layout?.overridable || [])]);
  const byKey = new Map((columns || []).map((c) => [c.key, c]));
  const days = reviewDaysOf(layout);
  const todayDate = toExcelDate(today ?? pacificDay(new Date()));
  return (rows || []).filter((r) => r && typeof r === "object").map((r) => {
    const blank = {};
    const received = toExcelDate(pacificDay(r.receivedByNyaAt));
    const returned = toExcelDate(pacificDay(r.respondedByNyaAt));
    const due = received ? addDays(received, days) : null;
    const server = {
      "Submittal No.": empty(r.number) ? null : String(r.number),
      "Spec No.": empty(r.specSection) ? null : String(r.specSection),
      version: Number.isFinite(Number(r.revision)) && !empty(r.revision) ? Number(r.revision) : null,
      Priority: empty(r.priority) ? null : String(r.priority),
      Description: empty(r.title) ? null : String(r.title),
      "Rec'd": received,
      // the sheet: =IF(F="","",IF(AND(J="",TODAY()>F+N),"OVERDUE",F+N))
      due: !due ? null : !returned && todayDate && todayDate > due ? OVERDUE : due,
      // a calendar date: its own day, never shifted to Pacific time
      "Due (ACC)": empty(r.nyaDueDate) ? null : toExcelDate(String(r.nyaDueDate).slice(0, 10)),
      Returned: returned,
      "Days Held": Number.isFinite(Number(r.daysHeld)) && !empty(r.daysHeld) ? Number(r.daysHeld) : null,
      "Approval Response": empty(r.response) ? null : String(r.response),
    };
    if (server["Submittal No."] === null) blank["Submittal No."] = NO_NUMBER;
    if (server["Due (ACC)"] === null) blank["Due (ACC)"] = NO_NYA_TASK;
    const values = sourceHeaders.map((header) => {
      if (DUE_HEADER.test(header)) return server.due;
      if (team.has(header)) {
        const key = layout?.mapping?.[header]?.key;
        const column = key ? byKey.get(key) : null;
        return column ? teamCellValue(column, header, r[key], people) : null;
      }
      return Object.hasOwn(server, header) ? server[header] : null;
    });
    return { values, _blank: blank, number: server["Submittal No."] };
  });
}

/** Map(header -> why) of the columns some row left blank, in sheet order. */
function blankColumns(built, headers) {
  const found = new Map();
  for (const r of built) for (const [h, why] of Object.entries(r._blank || {})) if (!found.has(h)) found.set(h, why);
  return new Map(headers.filter((h) => found.has(h)).map((h) => [h, found.get(h)]));
}

const isDateHeader = (h) => h === "Rec'd" || h === "Due (ACC)" || h === "Returned" || DUE_HEADER.test(h);

/**
 * The Submittals sheet workbook of `rows` (submittal view rows). `meta`: {ExcelJS, columns (the
 * view's NYA columns), exportedAt, today ("YYYY-MM-DD", Pacific; default: exportedAt's), group}.
 * Header notes say each blank column and why, and the review days used.
 */
export function buildSubmittalLog(rows, layout, meta = {}) {
  const { ExcelJS, columns = null, exportedAt = new Date(), group = null } = meta;
  const today = meta.today ?? pacificDay(exportedAt);
  const built = Array.isArray(meta.built) ? meta.built : buildSubmittalLogRows(rows, { layout, columns, today });
  const sourceHeaders = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const headers = submittalLogHeaders(layout);
  const days = reviewDaysOf(layout);
  const blank = blankColumns(built, sourceHeaders);
  const fromLayout = layoutNotes(layout);
  for (const [h, why] of fromLayout.blank) if (!blank.has(h)) blank.set(h, why);

  const wb = new ExcelJS.Workbook();
  wb.creator = "CA Document Manager";
  wb.created = exportedAt;
  if (group) wb.subject = `Show: ${exportGroupLabel(group)}`;
  const ws = wb.addWorksheet("Submittals", { views: [{ state: "frozen", ySplit: 1 }] });
  ws.columns = headers.map((header) => ({
    header,
    key: header,
    width: header === "Description" || header === "Approval Response" || header === "Addl Notes" ? 48 : isDateHeader(header) ? 13 : 16,
  }));
  ws.getRow(1).font = { bold: true };
  sourceHeaders.forEach((source, i) => {
    const lines = [
      blank.has(source) ? `Left blank: ${blank.get(source)}.` : "",
      ...(fromLayout.headerNotes.get(source) || []),
      DUE_HEADER.test(source) ? `Rec'd + ${days} days (this project's review days); OVERDUE when not returned by then.` : "",
    ].filter(Boolean);
    if (lines.length) ws.getRow(1).getCell(i + 1).note = lines.join("\n");
  });
  for (const r of built) {
    const added = ws.addRow(r.values);
    r.values.forEach((v, i) => {
      if (v instanceof Date) added.getCell(i + 1).numFmt = DATE_FORMAT;
    });
  }
  return wb;
}

const TIMEOUT_MS = 15000;

/** The view's rows the log reads, for the shown group; mapped NYA columns with whole Notes. */
export async function fetchSubmittalLogRows(api, { viewId, q = "", group = null, nyaKeys = [] }) {
  let url = rowsRequestUrl({ view: viewId, q, fieldKeys: [...SUBMITTAL_LOG_FIELDS, ...nyaKeys], group });
  if (nyaKeys.length) url += `${url.includes("?") ? "&" : "?"}nyaFull=true`;
  const res = await api.get(url, { timeoutMs: TIMEOUT_MS });
  return res?.items || [];
}

/** The warning for blank columns ("" when none): columns grouped by reason. */
function blankMessage(blank, name) {
  if (!blank.size) return "";
  const byWhy = new Map();
  for (const [col, why] of blank) byWhy.set(why, [...(byWhy.get(why) || []), col]);
  return `Left blank in the ${name}: ${[...byWhy].map(([why, cols]) => `${cols.join(", ")} (${why})`).join("; ")}.`;
}

/**
 * The Submittals log export of the shown view and group: fresh rows from the server, the
 * workbook, then `save(buffer, fileName)`. Returns the rows exported (0 = nothing saved).
 * `warn`: the blank columns, in words.
 */
export async function exportSubmittalLog({ api, data, meta, group = null, layout, columns = null, people = undefined, loadExcel, save, now = () => new Date(), warn }) {
  const view = meta?.view || data?.view || "";
  const name = layout?.name || "Submittals log";
  const [items, { default: ExcelJS }] = await Promise.all([
    fetchSubmittalLogRows(api, { viewId: meta?.viewId, q: meta?.q || "", group, nyaKeys: mappedKeys(layout) }),
    loadExcel(),
  ]);
  if (!items.length) return 0;
  const exportedAt = now();
  const today = pacificDay(exportedAt);
  const built = buildSubmittalLogRows(items, { layout, columns, today, people });
  const wb = buildSubmittalLog(items, layout, { ExcelJS, columns, exportedAt, today, group, built });
  save(await wb.xlsx.writeBuffer(), exportFileName("Submittals_Log", view, group, formatFileStamp(exportedAt)));
  const sourceHeaders = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const blank = blankColumns(built, sourceHeaders);
  for (const [h, why] of layoutNotes(layout).blank) if (!blank.has(h)) blank.set(h, why);
  const said = blankMessage(blank, name);
  const missingTeam = (layout?.team || []).filter((h) => !layout?.mapping?.[h]);
  const teamSaid = missingTeam.length ? `No NYA column in this view for ${missingTeam.join(", ")}; left blank.` : "";
  const message = [said, teamSaid].filter(Boolean).join(" ");
  if (message) warn?.(message);
  return built.length;
}
