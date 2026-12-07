// "Export for Submittals log": the shown submittal view's rows in the team's Submittals sheet
// (UCSF's INC 3 log, header row 7), in its column order, so the rows paste as they are. One
// sheet row per table row = per submittal revision ("version"); a submittal's rows are regrouped
// oldest revision first, as the log has them. The server sends the rows (number, dates,
// response, NYA columns, the "NYA review due" date = Received + the project's NYA review time in
// business days, and that N in `meta.reviewBusinessDays`); this module orders the columns, marks
// OVERDUE as the sheet's formula does, and says every blank it leaves (header notes + a
// warning), never filling one from another value.

import { formatFileStamp } from "./dates.js";
import { exportFileName } from "./exportSheets.js";
import { exportGroupLabel } from "./viewGroups.js";
import { rowsRequestUrl } from "./views.js";
import { layoutNotes, mappedKeys, teamCellValue, toExcelDate } from "./inc3LogExport.js";

export const SUBMITTAL_LOG_HEADERS = Object.freeze([
  "Submittal No.", "Spec No.", "version", "Priority", "Description", "Rec'd",
  "Due (+21 business days)", "Due (ACC)", "Returned", "Days Held", "Approval Response", "Addl Notes",
  "Bluebeam Studio", "Engr", "Drawing/ Spec Impact", "INFO/NMA/ ACD",
]);
export const DEFAULT_REVIEW_DAYS = 21;
// the log's own "Due (+21 days)" and the app's "Due (+N business days)"
const DUE_HEADER = /^Due \(\+\d+ (?:business )?days\)$/;
const DATE_FORMAT = "mm/dd/yyyy";
// the submittal row keys the log reads (asked from the server with the mapped NYA columns)
export const SUBMITTAL_LOG_FIELDS = Object.freeze([
  "number", "specSection", "revision", "priority", "title", "receivedByNyaAt",
  "respondedByNyaAt", "daysHeld", "nyaDueDate", "nyaReviewDue", "response",
]);
const NO_NYA_TASK = "no open NYA review task in ACC";
const NO_NUMBER = "no number in ACC yet";
const NEVER_RETURNED = "earlier revision, NYA never returned it";
const NO_SERVER_DUE = "the server sent no NYA review due date; update the app";
const OVERDUE = "OVERDUE";
// the log columns fed by a row key an earlier revision leaves blank (row `_blank`)
const ROUND_COLUMNS = Object.freeze({ "Approval Response": "response" });
export const VERSION_NOTE = "One row per revision, as ACC numbers them (rev 0 = first).";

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

const validDays = (v) => {
  const n = Number(v);
  return v !== null && v !== undefined && v !== "" && Number.isInteger(n) && n >= 1 && n <= 90 ? n : null;
};

/**
 * The N of "Due (+N business days)": the rows' own (`meta.reviewBusinessDays`, the same build
 * as their `nyaReviewDue`), else the layout's (`reviewBusinessDays`), else 21.
 */
export const reviewDaysOf = (layout, rowsDays = null) =>
  validDays(rowsDays) ?? validDays(layout?.reviewBusinessDays) ?? DEFAULT_REVIEW_DAYS;

/** The sheet's headers, "Due (+N business days)" with the project's NYA review time. */
export function submittalLogHeaders(layout, rowsDays = null) {
  const headers = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const n = reviewDaysOf(layout, rowsDays);
  return headers.map((h) => (DUE_HEADER.test(h) ? `Due (+${n} business days)` : h));
}

const isEarlier = (r) => r?.isCurrentRevision === false;

/**
 * The rows in log order: each submittal's revision rows together at its first row's place,
 * oldest revision first (the table lists newest first); everything else keeps its order.
 */
export function logOrder(rows) {
  const list = (rows || []).filter((r) => r && typeof r === "object");
  const groups = new Map();
  const order = [];
  list.forEach((r, i) => {
    const key = r.submittalId ? `s:${r.submittalId}` : `r:${i}`;
    if (!groups.has(key)) {
      groups.set(key, []);
      order.push(key);
    }
    groups.get(key).push(r);
  });
  const rev = (r) => (Number.isInteger(r.revision) ? r.revision : -1);
  return order.flatMap((key) => groups.get(key).map((r, i) => [r, i]).sort((a, b) => rev(a[0]) - rev(b[0]) || a[1] - b[1]).map(([r]) => r));
}

/**
 * Sheet rows from submittal view rows: [{values: [...per header], _blank: {header: why},
 * number}], in log order (`logOrder`). `today`: the Pacific date ("YYYY-MM-DD") the "OVERDUE"
 * check uses (the sheet's `TODAY()`); `layout.mapping` fills the team columns from the view's
 * NYA columns (`columns`, by key). The due date is the server's `nyaReviewDue`; an earlier
 * revision is never OVERDUE.
 */
export function buildSubmittalLogRows(rows, { layout = null, columns = null, today, people = undefined } = {}) {
  const sourceHeaders = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const team = new Set([...(layout?.team || []), ...(layout?.overridable || [])]);
  const byKey = new Map((columns || []).map((c) => [c.key, c]));
  const todayDate = toExcelDate(today ?? pacificDay(new Date()));
  return logOrder(rows).map((r) => {
    const blank = {};
    const earlier = isEarlier(r);
    const received = toExcelDate(pacificDay(r.receivedByNyaAt));
    const returned = toExcelDate(pacificDay(r.respondedByNyaAt));
    const due = empty(r.nyaReviewDue) ? null : toExcelDate(String(r.nyaReviewDue).slice(0, 10));
    const server = {
      "Submittal No.": empty(r.number) ? null : String(r.number),
      "Spec No.": empty(r.specSection) ? null : String(r.specSection),
      version: Number.isFinite(Number(r.revision)) && !empty(r.revision) ? Number(r.revision) : null,
      Priority: empty(r.priority) ? null : String(r.priority),
      Description: empty(r.title) ? null : String(r.title),
      "Rec'd": received,
      // the sheet: =IF(F="","",IF(AND(J="",TODAY()>F+N),"OVERDUE",F+N)), N in business days;
      // an earlier revision can't still be held, so it shows its date
      due: !due ? null : !earlier && !returned && todayDate && todayDate > due ? OVERDUE : due,
      // a calendar date: its own day, never shifted to Pacific time
      "Due (ACC)": empty(r.nyaDueDate) ? null : toExcelDate(String(r.nyaDueDate).slice(0, 10)),
      Returned: returned,
      "Days Held": Number.isFinite(Number(r.daysHeld)) && !empty(r.daysHeld) ? Number(r.daysHeld) : null,
      "Approval Response": empty(r.response) ? null : String(r.response),
    };
    if (server["Submittal No."] === null) blank["Submittal No."] = NO_NUMBER;
    if (server["Due (ACC)"] === null) blank["Due (ACC)"] = NO_NYA_TASK;
    if (server["Days Held"] === null && earlier && received && !returned) blank["Days Held"] = NEVER_RETURNED;
    for (const [header, key] of Object.entries(ROUND_COLUMNS)) {
      if (server[header] === null && r._blank?.[key]) blank[header] = r._blank[key];
    }
    const dueHeader = sourceHeaders.find((h) => DUE_HEADER.test(h));
    if (dueHeader && received && !Object.hasOwn(r, "nyaReviewDue")) blank[dueHeader] = NO_SERVER_DUE;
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
 * view's NYA columns), exportedAt, today ("YYYY-MM-DD", Pacific; default: exportedAt's), group,
 * reviewDays (the rows' `meta.reviewBusinessDays`)}. Header notes say each blank column and
 * why, the NYA review time used and that a version is a revision.
 */
export function buildSubmittalLog(rows, layout, meta = {}) {
  const { ExcelJS, columns = null, exportedAt = new Date(), group = null, reviewDays = null } = meta;
  const today = meta.today ?? pacificDay(exportedAt);
  const built = Array.isArray(meta.built) ? meta.built : buildSubmittalLogRows(rows, { layout, columns, today });
  const sourceHeaders = layout?.headers?.length ? layout.headers : SUBMITTAL_LOG_HEADERS;
  const headers = submittalLogHeaders(layout, reviewDays);
  const days = reviewDaysOf(layout, reviewDays);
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
      DUE_HEADER.test(source)
        ? `Rec'd + ${days} business days (Mon-Fri, no holidays; this project's NYA review time); OVERDUE when not returned by then. Earlier revisions are never OVERDUE.`
        : "",
      source === "version" ? VERSION_NOTE : "",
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

/**
 * The view's rows the log reads, for the shown group; mapped NYA columns with whole Notes ->
 * {items, reviewDays} (`meta.reviewBusinessDays` of the same build, null from an older server).
 */
export async function fetchSubmittalLogRows(api, { viewId, q = "", group = null, nyaKeys = [] }) {
  let url = rowsRequestUrl({ view: viewId, q, fieldKeys: [...SUBMITTAL_LOG_FIELDS, ...nyaKeys], group });
  if (nyaKeys.length) url += `${url.includes("?") ? "&" : "?"}nyaFull=true`;
  const res = await api.get(url, { timeoutMs: TIMEOUT_MS });
  return { items: res?.items || [], reviewDays: res?.meta?.reviewBusinessDays ?? null };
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
  const [{ items, reviewDays }, { default: ExcelJS }] = await Promise.all([
    fetchSubmittalLogRows(api, { viewId: meta?.viewId, q: meta?.q || "", group, nyaKeys: mappedKeys(layout) }),
    loadExcel(),
  ]);
  if (!items.length) return 0;
  const exportedAt = now();
  const today = pacificDay(exportedAt);
  const built = buildSubmittalLogRows(items, { layout, columns, today, people });
  const wb = buildSubmittalLog(items, layout, { ExcelJS, columns, exportedAt, today, group, built, reviewDays });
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
