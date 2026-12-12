// "Export for INC 3 log": rows for the team's master sheet (RFIs tab), in its column order.
// The server derives each row (`inc3Log` field of GET /api/views/{view}?fields=inc3Log); this
// module only orders columns and turns "YYYY-MM-DD" dates into real dates for Excel.

import { formatDate, formatFileStamp } from "./dates.js";
import { exportFileName } from "./exportSheets.js";
import { exportGroupLabel } from "./viewGroups.js";
import { rowsRequestUrl } from "./views.js";
import { displayInternal, displayInternalInitials, mergeTeamValue } from "./internalColumns.js";
import { teamIds } from "./people.js";
import { convertedTexts } from "./api.js";

// fallback until the API with log layouts is deployed everywhere; remove next release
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

// the due column's slot (its key in the server's log row and the layout's headers); the sheet
// writes its header from the project's RFI review time (`inc3DueHeader`)
export const INC3_DUE_COLUMN = "Due (+7 days)";
export const INC3_LOG_DATE_COLUMNS = new Set(["RFI Rec'd", INC3_DUE_COLUMN, "Due (ACC)", "Returned"]);

/**
 * The due column's header from the rows' `meta.reviewTime` (the server's "Due (+5 business
 * days)"); today's "Due (+7 days)" without one (older server, or no saved review time).
 */
export function inc3DueHeader(reviewTime) {
  const header = reviewTime && typeof reviewTime === "object" ? reviewTime.header : null;
  return typeof header === "string" && header.trim() ? header : INC3_DUE_COLUMN;
}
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
const NUMBER_HEADER = "RFI Number";
// the server's round words after a later round's number ("4487.1 (reopened)", "(reopened 2)")
const ROUND_WORDS = /\s*\(reopened(?:\s+\d+)?\)\s*$/;
const YN_HEADER = /\(Y\/N\)\s*$/i;

/**
 * What an NYA value writes into a log header: Y / N for a Yes/No column under a "(Y/N)" header,
 * a real date for an NYA date, a Person team as its initials in order ("AG, AZ"; inactive or
 * left people keep theirs, no marker: the log holds initials; `people` = the `internalPeople`
 * map), else the shown text (labels, never ids); null for blank.
 */
export function teamCellValue(column, header, value, people = undefined) {
  if (empty(value)) return null;
  if (column?.type === "yesno" && YN_HEADER.test(header)) return value ? "Y" : "N";
  if (column?.type === "date") return toExcelDate(value);
  if (column?.type === "person") return displayInternalInitials(column, value, people);
  return displayInternal(column, value);
}

/**
 * The old texts of a converted Person column shown for one RFI ("" when none): this view's
 * source when it has one, else every source's text named by its view ("INC 2: ES; INC 3: JB").
 */
export function oldTextShown(entries) {
  const list = (entries || []).filter((e) => e && !empty(e.text));
  if (!list.length) return "";
  const own = list.filter((e) => e.thisView);
  if (own.length) return own.map((e) => e.text).join("; ");
  if (list.length === 1) return list[0].text;
  return list.map((e) => (e.viewName ? `${e.viewName}: ${e.text}` : e.text)).join("; ");
}

/** A Person column made by a Text -> Person convert (its old texts are read for the log). */
const isConverted = (column) =>
  column?.type === "person" && Array.isArray(column.convertedFrom) && column.convertedFrom.length > 0;

const EXT = /\.[A-Za-z0-9]{1,5}$/;

/** A Files value as the log writes it: file names, extension dropped, joined "; " (null: none). */
export function filesLogText(value) {
  const names = (Array.isArray(value) ? value : [])
    .map((f) => String(f?.name ?? "").trim().replace(EXT, ""))
    .filter(Boolean);
  return names.length ? names.join("; ") : null;
}

function serverCell(header, log) {
  const v = log[header];
  if (empty(v)) return null;
  if (INC3_LOG_DATE_COLUMNS.has(header)) return toExcelDate(v);
  if (header === "Days Held") return Number.isFinite(Number(v)) ? Number(v) : null;
  return String(v);
}

/**
 * Sheet rows from view rows: [{values: [...per header], suggested: Set(header), notes:
 * Map(header -> note)}], sorted by RFI number (numeric, revisions after their base). Rows
 * without an `inc3Log` are skipped. `layout` (GET /views/{v}/log-layouts; null = older server):
 * its headers order the row and its `mapping` fills the team columns from the view's NYA
 * columns (`columns`: by key) through `mergeTeamValue`, the server's rule.
 */
export function buildInc3LogRows(rows, { layout = null, columns = null, people = undefined, oldTexts = null } = {}) {
  const headers = layout?.headers?.length ? layout.headers : INC3_LOG_COLUMNS;
  const byKey = new Map((columns || []).map((c) => [c.key, c]));
  const out = [];
  const sortKeys = new Map(); // index in `out` -> {base, round}: kept off the built rows
  for (const r of rows || []) {
    const log = r?.[INC3_LOG_FIELD];
    if (!log || typeof log !== "object") continue;
    const suggested = new Set(Array.isArray(log._suggested) ? log._suggested : []);
    const notes = new Map();
    let disagree = false;
    let oldText = false;
    const values = headers.map((header) => {
      const server = serverCell(header, log);
      if (!layout) return server;
      if ((layout.columnWins || []).includes(header)) {
        // the view's own column (SSK#: Files) always wins, also blank; unmapped: the server's
        const winKey = layout.mapping?.[header]?.key;
        if (!winKey || !byKey.get(winKey)) return server;
        suggested.delete(header);
        return filesLogText(r[winKey]);
      }
      const isTeam = (layout.team || []).includes(header) || (layout.overridable || []).includes(header);
      if (!isTeam) return server;
      const key = layout.mapping?.[header]?.key;
      const column = key ? byKey.get(key) : null;
      let team = column ? teamCellValue(column, header, r[key], people) : null;
      // unassigned since the Text -> Person convert: the old text stays, with a note, until a
      // PM assigns a team (never silently the response tag or a blank cell)
      const old = team === null && isConverted(column) && oldTexts ? oldTextShown(oldTexts[r.id]) : "";
      if (old) team = old;
      const merged = mergeTeamValue(header, layout, team, server);
      // the server's "suggested" mark stays only while its value is the one written
      if (!merged.suggested && merged.value !== server) suggested.delete(header);
      if (merged.note) disagree = true;
      if (old) {
        oldText = true;
        notes.set(header, [`${header}: not yet assigned in the app; old text "${old}"`, merged.note].filter(Boolean).join("\n"));
      } else if (merged.note) {
        notes.set(header, merged.note);
      }
      return merged.value ?? null;
    });
    const rounds = Number(log._rounds);
    // a review round row of a reopened RFI sorts by its RFI's number, then round (older first)
    sortKeys.set(out.length, { base: r.customIdentifier ?? null, round: Number.isInteger(r.round) ? r.round : 1 });
    out.push({
      values,
      suggested,
      notes,
      disagree,
      oldText,
      number: log[NUMBER_HEADER] ?? null,
      // one row per RFI: an RFI NYA answered more than once, or back with NYA for a new round,
      // says so on its RFI Number cell (never silent)
      rounds: Number.isFinite(rounds) ? rounds : null,
      roundsNote: rounds > 1 && log._roundsNote ? String(log._roundsNote) : null,
      backSince: r._backWithNya ? formatDate(r._backWithNya) : null,
    });
  }
  // the RFI's own number (a round row's "RFI Number" reads "4487.1 (reopened)"): its rounds
  // stay next to each other, round 1 first, whatever the round words compare as
  const keyed = out.map((row, i) => {
    const k = sortKeys.get(i);
    if (k.round < 2) return { row, number: row.number, round: k.round };
    // the rows request may leave the number column out: the label without its round words
    const base = k.base != null && k.base !== "" ? String(k.base) : String(row.number ?? "").replace(ROUND_WORDS, "");
    return { row, number: base, round: k.round };
  });
  const num = (e) => {
    const n = parseFloat(e.number ?? "");
    return Number.isNaN(n) ? Infinity : n;
  };
  return keyed
    .sort((a, b) => num(a) - num(b) || String(a.number).localeCompare(String(b.number)) || a.round - b.round)
    .map((e) => e.row);
}

/**
 * Header notes from a layout's mapping: an ambiguous team header is left blank and said (Map
 * header -> why, merged into the blank columns); a team header with no NYA column says so; NYA
 * columns outside the log are named on "Hot RFIs" (else the first header).
 */
export function layoutNotes(layout) {
  const blank = new Map();
  const headerNotes = new Map();
  if (!layout) return { blank, headerNotes };
  const add = (h, line) => headerNotes.set(h, [...(headerNotes.get(h) || []), line]);
  for (const header of layout.team || []) {
    const m = layout.mapping?.[header];
    if (m?.ambiguous) blank.set(header, `${m.ambiguous.length} NYA columns match: ${m.ambiguous.join(", ")}`);
    else if (!m?.key) add(header, `No NYA column named ${header} in this view.`);
  }
  for (const header of layout.overridable || []) {
    const m = layout.mapping?.[header];
    if (m?.ambiguous) add(header, `Server value kept: ${m.ambiguous.length} NYA columns match (${m.ambiguous.join(", ")}).`);
  }
  if (layout.notInLayout?.length) {
    const at = (layout.headers || []).includes("Hot RFIs") ? "Hot RFIs" : layout.headers?.[0];
    if (at) add(at, `Not in this log: ${layout.notInLayout.join(", ")}.`);
  }
  return { blank, headerNotes };
}

/** Rows whose team Engr differs from the response tag, as one warning ("" when none). */
export function disagreementMessage(rows) {
  // built rows say whether a note is a disagreement; hand-made ones count any note
  const numbers = (rows || []).filter((r) => (r.disagree !== undefined ? r.disagree : r.notes?.size)).map((r) => r.number);
  if (!numbers.length) return "";
  return `The team's Engr differs from the response tag for RFI ${numbers.join(", ")}; the team's value was exported (see the Engr notes).`;
}

/** RFIs whose Engr shows the old text of a converted column, as one warning ("" when none). */
export function oldTextMessage(rows, header = "Engr") {
  const numbers = (rows || []).filter((r) => r.oldText).map((r) => r.number);
  if (!numbers.length) return "";
  return `${header} not assigned since the convert (old text shown): RFI ${numbers.join(", ")}. Assign the team in the app to replace it.`;
}

/** Said when the old texts of a converted Person column could not be read. */
export const oldTextsFailedMessage = (header = "Engr") =>
  `Old ${header} texts could not be read; ${header} shows the response tag for unassigned RFIs.`;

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
  const number = (r) => r.number;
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
export function blankInc3LogColumns(rows, headers = INC3_LOG_COLUMNS) {
  const found = new Map();
  for (const r of rows || []) {
    const blank = r?.[INC3_LOG_FIELD]?._blank;
    if (!blank || typeof blank !== "object") continue;
    for (const [col, why] of Object.entries(blank)) {
      if (!found.has(col)) found.set(col, String(why));
    }
  }
  return new Map(headers.filter((c) => found.has(c)).map((c) => [c, found.get(c)]));
}

/** The warning for blank columns ("" when none): columns grouped by reason. */
export function blankColumnsMessage(blank, name = "INC 3 log") {
  if (!blank || !blank.size) return "";
  const byWhy = new Map();
  for (const [col, why] of blank) byWhy.set(why, [...(byWhy.get(why) || []), col]);
  const parts = [...byWhy].map(([why, cols]) => `${cols.join(", ")} (${why})`);
  return `Left blank in the ${name}: ${parts.join("; ")}.`;
}

/**
 * The team's master-sheet layout: exact headers/order, real dates, suggested cells italic.
 * `group` (conditions mode) is named in the workbook's subject ("Show: Closed"); the RFIs
 * sheet's header row stays the master sheet's so the rows paste as they are.
 */
export function buildInc3LogWorkbook(Excel, rows, exportedAt, { group, blank, rounds, headers = INC3_LOG_COLUMNS, headerNotes, dueHeader = INC3_DUE_COLUMN } = {}) {
  const wb = new Excel.Workbook();
  wb.creator = "CA Document Manager";
  wb.created = exportedAt;
  if (group) wb.subject = `Show: ${exportGroupLabel(group)}`;
  const ws = wb.addWorksheet("RFIs", { views: [{ state: "frozen", ySplit: 1 }] });
  ws.columns = headers.map((header) => ({
    // the due column says the project's review time ("Due (+5 business days)")
    header: header === INC3_DUE_COLUMN ? dueHeader : header,
    key: header,
    width: header === "Response" || header === "Description" ? 60 : INC3_LOG_DATE_COLUMNS.has(header) ? 13 : 16,
  }));
  ws.getRow(1).font = { bold: true };
  // a column left blank says why on its header (the header text stays the master sheet's)
  const header = rounds ? roundsHeaderNote(rounds) : "";
  headers.forEach((col, i) => {
    const lines = [
      blank?.has(col) ? `Left blank: ${blank.get(col)}.` : "",
      ...(headerNotes?.get(col) || []),
      col === NUMBER_COLUMN ? header : "",
    ].filter(Boolean);
    if (lines.length) ws.getRow(1).getCell(i + 1).note = lines.join("\n");
  });
  for (const r of rows) {
    const row = ws.addRow(r.values);
    headers.forEach((col, i) => {
      const cell = row.getCell(i + 1);
      const teamNote = r.notes?.get(col);
      if (teamNote) cell.note = teamNote;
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
 * list (the saved view's rows by id) and for the shown group; `nyaKeys` (the layout's mapped
 * NYA columns) come with whole Notes (`nyaFull=true`), never the table's cut preview.
 */
export async function fetchInc3LogRows(api, args) {
  return (await fetchInc3LogAnswer(api, args)).items;
}

/**
 * As fetchInc3LogRows, with the answer's Person labels and the review time its due dates were
 * built with: {items, internalPeople, reviewTime (null from an older server)}.
 */
export async function fetchInc3LogAnswer(api, { viewId, q = "", group = null, nyaKeys = [] }) {
  let url = rowsRequestUrl({ view: viewId, q, fieldKeys: [INC3_LOG_FIELD, ...nyaKeys], group });
  if (nyaKeys.length) url += `${url.includes("?") ? "&" : "?"}nyaFull=true`;
  const res = await api.get(url, { timeoutMs: INC3_TIMEOUT_MS });
  const people = res?.internalPeople;
  return {
    items: res?.items || [],
    internalPeople: people && typeof people === "object" ? people : {},
    reviewTime: res?.meta?.reviewTime ?? null,
  };
}

/**
 * The converted Person column a layout maps ({header, column}) when some row has no team in it
 * (its old texts are read for those rows); null when there is nothing to read.
 */
export function convertedMapping(layout, columns, items) {
  const byKey = new Map((columns || []).map((c) => [c.key, c]));
  for (const header of layout?.headers || []) {
    const key = layout.mapping?.[header]?.key;
    const column = key ? byKey.get(key) : null;
    if (!isConverted(column)) continue;
    if ((items || []).some((r) => r?.[INC3_LOG_FIELD] && !teamIds(r[key]).length)) return { header, column };
  }
  return null;
}

/** The NYA keys a layout's mapping fills (each once, in header order). */
export function mappedKeys(layout) {
  const keys = [];
  for (const h of layout?.headers || []) {
    const k = layout.mapping?.[h]?.key;
    if (k && !keys.includes(k)) keys.push(k);
  }
  return keys;
}

const filePrefix = (layout) =>
  !layout || layout.id === "inc3-log" ? "INC3_Log" : String(layout.name || "Log").replace(/[^A-Za-z0-9]+/g, "_");

/**
 * A log export of the shown view and group: fresh rows from the server (by the view's id), the
 * workbook, then `save(buffer, fileName)`. Returns the rows exported (0 = nothing to export,
 * nothing saved). `layout`: one answer of GET /views/{v}/log-layouts (null = older server: the
 * INC 3 headers, team columns blank); `columns`: the view's NYA columns (types, labels).
 * `loadExcel`: resolves to the xlsx writer module (`lib/excel.js`). `warn`: blank columns, Engr disagreements.
 */
export async function exportInc3Log({ api, data, meta, group = null, layout = null, columns = null, people = undefined, loadExcel, save, now = () => new Date(), warn, notice }) {
  const view = meta?.view || data?.view || "";
  const name = layout?.name || "INC 3 log";
  const headers = layout?.headers?.length ? layout.headers : INC3_LOG_COLUMNS;
  const [answer, Excel] = await Promise.all([
    fetchInc3LogAnswer(api, { viewId: meta?.viewId, q: meta?.q || "", group, nyaKeys: mappedKeys(layout) }),
    loadExcel(),
  ]);
  const items = answer.items;
  // the view's labels, then the ones this answer brought (a later entry wins)
  const labels = { ...(people || {}), ...answer.internalPeople };
  // one read of a converted Person column's old texts, only when some row has no team
  const conv = layout ? convertedMapping(layout, columns, items) : null;
  let oldTexts = null;
  let oldTextsFailed = false;
  if (conv) {
    try {
      oldTexts = (await convertedTexts(api, conv.column.id, meta?.viewId, { timeoutMs: INC3_TIMEOUT_MS }))?.texts || {};
    } catch {
      oldTextsFailed = true; // said below; those cells keep the response tag
    }
  }
  const rows = buildInc3LogRows(items, { layout, columns, people: labels, oldTexts });
  if (!rows.length) return 0;
  const exportedAt = now();
  const fromLayout = layoutNotes(layout);
  const blank = blankInc3LogColumns(items, headers);
  for (const [h, why] of fromLayout.blank) if (!blank.has(h)) blank.set(h, why);
  const rounds = roundsSummary(rows);
  const wb = buildInc3LogWorkbook(Excel, rows, exportedAt, {
    group, blank, rounds, headers, headerNotes: fromLayout.headerNotes, dueHeader: inc3DueHeader(answer.reviewTime),
  });
  save(await wb.xlsx.writeBuffer(), exportFileName(filePrefix(layout), view, group, formatFileStamp(exportedAt)));
  if (blank.size) warn?.(blankColumnsMessage(blank, name));
  const differs = disagreementMessage(rows);
  if (differs) warn?.(differs);
  const old = oldTextMessage(rows, conv?.header);
  if (old) warn?.(old);
  if (oldTextsFailed) warn?.(oldTextsFailedMessage(conv.header));
  const said = roundsToastText(rounds);
  if (said) notice?.(`${name.charAt(0).toUpperCase()}${name.slice(1)} exported. ${said}`);
  return rows.length;
}
