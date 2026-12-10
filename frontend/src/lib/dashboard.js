// Response dashboard: words, number formatting, URL params and the Excel sheets. The payload is
// GET /api/projects/{pid}/dashboard (backend/dashboard.py, dashboard_metrics.py); every number
// that can't be computed arrives as null and is shown as "—", never 0 or 0%.
import { formatCalendarDate, formatDateTime } from "./dates.js";
import { exportFileName } from "./exportSheets.js";
import { splitRound } from "./itemKinds.js";
export { dashboardUrl } from "./api.js";

export const WEEK_CHOICES = [13, 26, 52, 104];
export const DEFAULT_WEEKS = 26;
export const DASH = "—";
/** The dashboard counts RFIs: a project with RFIs turned off gets this note instead. */
export const RFIS_OFF_TEXT =
  "RFIs are turned off for this project, so there is no response dashboard. An Admin can turn them on in Project setup.";
export const PROJECT_SCOPE_NAME = "All RFIs NYA took part in";
export const SCOPE_GONE_NOTICE = "That view is not available; showing all RFIs NYA took part in.";
// "Open RFIs per engineer" (people-directory Task 9c): a project-wide Person column's teams
export const ENGINEER_TITLE = "Open RFIs per engineer";
export const ENGINEER_PROMPT = "Add a project-wide Person column to see open RFIs per engineer.";
export const ENGINEER_NONE = "No project-wide Person column yet.";
export const ENGINEER_FOOTNOTE = "An RFI with two engineers counts for both.";
export const ENGINEER_NO_SHEET = "Open RFIs per engineer: not exported (this project has no project-wide Person column).";
export const personGoneNotice = (first) =>
  first ? `That Person column is no longer available; showing ${first}.` : "That Person column is no longer available.";
export const CAVEAT_BASE =
  "Business days: Monday to Friday; holidays not excluded.";
/** The due date the dashboard counts against (`overdueBy` of the payload; the project's "Overdue by"). */
export const dueColumnName = (overdueBy) => (overdueBy === "review_time" ? "NYA due (calculated)" : "Due (ACC)");
export const caveat = (overdueBy) =>
  overdueBy === "review_time"
    ? `${CAVEAT_BASE} Due dates are NYA due (calculated): Received by NYA + the NYA review time.`
    : `${CAVEAT_BASE} Due dates are ACC's current due date.`;
// today's words (no `overdueBy`: an older server counted by ACC's due date)
export const CAVEAT = caveat("acc");
export const WAITING_CAVEAT =
  "Waiting time starts when the RFI last came to NYA, as first seen by a sync (no syncs 8 pm to 6 am Pacific), " +
  "or at the received date when no such change was seen since the RFI was first synced; a re-assignment back " +
  "to NYA without a status change, or an RFI that came to NYA through a change of the received rule, is not " +
  "seen as a new start.";
export const AGING_ORDER = ["0-2", "3-5", "6-10", "11-20", "21+"];

/** Data-quality keys in display order, with their words. */
export const DATA_QUALITY = [
  ["historyUnread", "Received date estimated: NYA's history for it not read yet"],
  ["ruleNotInHistory", "Received date is the rule's fallback date (history shows no receipt under the current rule)"],
  ["legacyRule", "Received date from the earlier received rule"],
  ["noReceivedDate", "No received date (not in the timing numbers)"],
  ["earlyResponse", "NYA's response is dated before the received date (not counted as answered)"],
  ["waitingSinceUnknown", "Waiting since unknown"],
  [
    "waitingSinceEstimated",
    "Waiting since estimated from the received date (the RFI was already with NYA when it was first synced, or before conditions mode)",
  ],
  ["earlierAccount", "Answered through an ACC account that is no longer connected (not counted)"],
];

export const ROLE_WORDS = { assignee: "Assignee", co_reviewer: "Co-reviewer", both: "Both" };

export function readDashboardParams(search = window.location.search) {
  const p = new URLSearchParams(search);
  const weeks = Number(p.get("weeks"));
  return {
    scope: p.get("scope") || null,
    weeks: WEEK_CHOICES.includes(weeks) ? weeks : DEFAULT_WEEKS,
    person: p.get("person") || null,
  };
}

/** Scope / weeks / person column into the URL (defaults dropped), no history entry. */
export function writeDashboardParams({ scope = null, weeks = DEFAULT_WEEKS, person = null } = {}) {
  const url = new URL(window.location.href);
  if (person) url.searchParams.set("person", person);
  else url.searchParams.delete("person");
  if (scope) url.searchParams.set("scope", scope);
  else url.searchParams.delete("scope");
  if (weeks && weeks !== DEFAULT_WEEKS) url.searchParams.set("weeks", String(weeks));
  else url.searchParams.delete("weeks");
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

export function clearDashboardParams() {
  const url = new URL(window.location.href);
  if (!["scope", "weeks", "person"].some((k) => url.searchParams.has(k))) return;
  url.searchParams.delete("scope");
  url.searchParams.delete("weeks");
  url.searchParams.delete("person");
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

const isNum = (n) => typeof n === "number" && Number.isFinite(n);

export function formatDays(n) {
  if (!isNum(n)) return DASH;
  return `${n} business day${n === 1 ? "" : "s"}`;
}

export function formatRate(r) {
  return isNum(r) ? `${Math.round(r * 100)}%` : DASH;
}

export const formatCount = (n) => (isNum(n) ? String(n) : DASH);

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const LONG_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const parts = (start) => {
  const [y, m, d] = String(start).split("-").map(Number);
  return { y, m, d };
};

/** Axis tick: "Nov 30" / "Dec 2026", or "This week (so far)" / "This month (so far)". */
export function pointLabel(start, unit, partial = false) {
  if (partial) return unit === "month" ? "This month (so far)" : "This week (so far)";
  const { y, m, d } = parts(start);
  return unit === "month" ? `${MONTHS[m - 1]} ${y}` : `${MONTHS[m - 1]} ${d}`;
}

/** Tooltip / table row: "Week of 11/30/2026" / "December 2026". */
export function pointLongLabel(start, unit) {
  const { y, m } = parts(start);
  return unit === "month" ? `${LONG_MONTHS[m - 1]} ${y}` : `Week of ${formatCalendarDate(start)}`;
}

/**
 * The RFI page link of a detail row's number. A later review round's row is named by the server
 * ("04487.1 (reopened)", "(reopened 2)"): the link names the RFI and its round
 * (`?rfi=04487.1&round=2`), which opens that round's row.
 */
export function rfiLink(projectId, number) {
  const { number: rfi, round } = splitRound(number);
  const p = new URLSearchParams({ project: projectId, rfi: round !== null ? rfi : number });
  if (round !== null && round > 1) p.set("round", String(round));
  p.set("show", "all");
  return `?${p.toString()}`;
}

export function weeksWords(weeks) {
  return `last ${weeks} weeks`;
}

/** The non-zero data-quality lines: [{key, text, count, numbers, more}]. */
export function dataQualityLines(dq) {
  return DATA_QUALITY.flatMap(([key, text]) => {
    const v = dq?.[key];
    return v && v.count > 0 ? [{ key, text, count: v.count, numbers: v.numbers || [], more: v.more || 0 }] : [];
  });
}

export function onTimeLine(onTime, overdueBy) {
  if (!onTime || !isNum(onTime.rate)) return "No answers with a due date in this period";
  const total = onTime.onTime + onTime.late;
  const tail = onTime.noDueDate ? `; ${onTime.noDueDate} had no due date` : "";
  return `${onTime.onTime} of ${total} answered by the ${dueColumnName(overdueBy)} date${tail}`;
}

/**
 * The "Open RFIs per engineer" rows: one per person (label with its status words, never an id),
 * then "No engineer assigned", then the total (each RFI once). [] without a Person column.
 */
export function engineerRows(byEngineer) {
  if (!byEngineer?.column) return [];
  const row = (r, kind) => ({
    kind,
    label: r.label,
    initials: r.initials || "",
    awaitingNya: r.awaitingNya ?? 0,
    overdue: r.overdue ?? 0,
    dueSoon: r.dueSoon ?? 0,
    oldestAgeDays: r.oldestAgeDays ?? null,
    lead: kind === "person" ? r.lead ?? 0 : null,
  });
  const out = (byEngineer.rows || []).map((r) => row(r, "person"));
  if (byEngineer.unassigned) out.push(row(byEngineer.unassigned, "unassigned"));
  if (byEngineer.total) out.push(row({ ...byEngineer.total, label: "Total (each RFI once)" }, "total"));
  return out;
}

const SUMMARY_COLS = [
  { key: "item", header: "Item", type: "string" },
  { key: "value", header: "Value", type: "string" },
];
const yesNo = (v) => (v === true ? "Yes" : v === false ? "No" : "");
const toDate = (iso) => (iso ? String(iso).slice(0, 10) : null);

/** The export's sheets: [{name, columns:[{key, header, type}], rows}] (types: string|int|date|datetime). */
export function buildDashboardSheets(data, meta = {}) {
  const w = data?.window || {};
  const rt = data?.responseTime || {};
  const now = data?.now || {};
  const unit = data?.series?.unit === "month" ? "month" : "week";
  const summary = [
    ["Project", meta.project ?? ""],
    ["Scope", meta.scopeName ?? PROJECT_SCOPE_NAME],
    ["Period", weeksWords(data?.weeks ?? DEFAULT_WEEKS)],
    ["Generated", formatDateTime(data?.generatedAt)],
    ["Data as of", meta.dataAsOf ? formatDateTime(meta.dataAsOf) : "never synced"],
    ...(meta.warnings || []).map((t) => ["Warning", String(t)]),
    ["Received", formatCount(w.received)],
    ["Answered", formatCount(w.answered)],
    ["Awaiting NYA", formatCount(w.awaiting)],
    ["Moved on without a NYA answer", formatCount(w.movedOn)],
    ["Too recent (received in the last 5 business days)", formatCount(w.tooRecent)],
    ["Answered so far", formatRate(w.answeredRate)],
    ["On time", `${formatRate(w.onTime?.rate)}: ${onTimeLine(w.onTime, data?.overdueBy)}`],
    ["Median response", formatDays(rt.medianDays)],
    ["90% within", formatDays(rt.p90Days)],
    ["Responses", formatCount(rt.responses)],
    ["With NYA now", formatCount(now.withNyaNow)],
    ["Awaiting NYA now", formatCount(now.awaitingNya)],
    ["Answered, waiting on others", formatCount(now.answeredWaitingOnOthers?.count)],
    ["Overdue", formatCount(now.overdue)],
    ["Due today", formatCount(now.dueToday)],
    ["Due in the next 5 business days", formatCount(now.dueSoon)],
    ["Oldest waiting", formatDays(now.oldestAgeDays)],
    ...(w.answered == null ? [["Response numbers", "Not shown: NYA's answers can't be attributed (see warnings)"]] : []),
    ...dataQualityLines(data?.dataQuality).map((l) => ["Data quality", `${l.text}: ${l.count}`]),
    ...(data?.byEngineer && !data.byEngineer.column ? [["Note", ENGINEER_NO_SHEET]] : []),
    ...(engineerRows(data?.byEngineer).length ? [["Note", ENGINEER_FOOTNOTE]] : []),
    ["Note", caveat(data?.overdueBy)],
  ];
  const sheets = [{ name: "Summary", columns: SUMMARY_COLS, rows: summary.map(([item, value]) => ({ item, value })) }];
  sheets.push({
    name: unit === "month" ? "Monthly" : "Weekly",
    columns: [
      { key: "period", header: unit === "month" ? "Month" : "Week", type: "string" },
      { key: "received", header: "Received", type: "int" },
      { key: "answered", header: "Answered", type: "int" },
      { key: "medianDays", header: "Median business days", type: "int" },
      { key: "responses", header: "Responses", type: "int" },
      { key: "onTime", header: "On time", type: "int" },
      { key: "late", header: "Late", type: "int" },
    ],
    rows: (data?.series?.points || []).map((p) => ({
      ...p,
      period: `${pointLongLabel(p.start, unit)}${p.partial ? " (so far)" : ""}`,
    })),
  });
  sheets.push({
    name: "With NYA now",
    columns: [
      { key: "number", header: "RFI", type: "string" },
      { key: "title", header: "Title", type: "string" },
      { key: "awaiting", header: "Awaiting NYA", type: "string" },
      { key: "role", header: "NYA role", type: "string" },
      { key: "waitingSince", header: "Waiting since", type: "date" },
      { key: "ageDays", header: "Business days waiting", type: "int" },
      { key: "due", header: dueColumnName(data?.overdueBy), type: "date" },
      { key: "overdue", header: "Overdue", type: "string" },
      { key: "assignees", header: "Who holds it in ACC", type: "string" },
    ],
    rows: (data?.open || []).map((r) => ({
      number: r.number,
      title: r.title,
      awaiting: yesNo(r.awaiting),
      role: ROLE_WORDS[r.nyaRole] || "",
      waitingSince: toDate(r.waitingSince),
      ageDays: r.ageDays,
      due: toDate(r.due),
      overdue: yesNo(r.overdue),
      assignees: (r.assignees || []).join(", "),
    })),
  });
  sheets.push({
    name: "Who holds it in ACC",
    columns: [
      { key: "label", header: "Holder", type: "string" },
      { key: "awaitingNya", header: "Awaiting NYA", type: "int" },
      { key: "answeredWaitingOnOthers", header: "Answered, waiting on others", type: "int" },
      { key: "overdue", header: "Overdue", type: "int" },
      { key: "oldestAgeDays", header: "Oldest waiting (business days)", type: "int" },
    ],
    rows: data?.byAssignee?.rows || [],
  });
  const engineers = engineerRows(data?.byEngineer);
  if (engineers.length) {
    sheets.push({
      name: ENGINEER_TITLE,
      columns: [
        { key: "label", header: `Engineer (${data.byEngineer.column.name || "Person column"})`, type: "string" },
        { key: "initials", header: "Initials", type: "string" },
        { key: "awaitingNya", header: "Awaiting NYA", type: "int" },
        { key: "overdue", header: "Overdue", type: "int" },
        { key: "dueSoon", header: "Due in the next 5 business days", type: "int" },
        { key: "oldestAgeDays", header: "Oldest waiting (business days)", type: "int" },
        { key: "lead", header: "Lead on", type: "int" },
      ],
      rows: engineers,
    });
  }
  if (data?.byInitials) {
    sheets.push({
      name: "By response initials",
      columns: [
        { key: "label", header: "Initials", type: "string" },
        { key: "responded", header: "Responses", type: "int" },
        { key: "medianDays", header: "Median business days", type: "int" },
        { key: "onTime", header: "On time", type: "int" },
        { key: "late", header: "Late", type: "int" },
      ],
      rows: data.byInitials.rows || [],
    });
  }
  sheets.push({
    name: "RFIs",
    columns: [
      { key: "number", header: "RFI", type: "string" },
      { key: "title", header: "Title", type: "string" },
      { key: "status", header: "Status", type: "string" },
      { key: "group", header: "Group", type: "string" },
      { key: "received", header: "Received by NYA", type: "datetime" },
      { key: "receivedReason", header: "Received date source", type: "string" },
      { key: "answered", header: "Responded by NYA", type: "datetime" },
      { key: "businessDays", header: "Business days", type: "int" },
      { key: "calendarDays", header: "Calendar days", type: "int" },
      { key: "due", header: dueColumnName(data?.overdueBy), type: "date" },
      { key: "overdue", header: "Overdue", type: "string" },
      { key: "onTime", header: "On time", type: "string" },
      { key: "assignees", header: "Who holds it in ACC", type: "string" },
      ...(data?.rfis?.some((r) => "initials" in r) ? [{ key: "initials", header: "Response initials", type: "string" }] : []),
    ],
    rows: (data?.rfis || []).map((r) => ({
      ...r,
      receivedReason: r.receivedReason || (r.received ? "Exact" : ""),
      due: toDate(r.due),
      overdue: yesNo(r.overdue),
      onTime: yesNo(r.onTime),
      assignees: (r.assignees || []).join(", "),
    })),
  });
  sheets.push({
    name: "Data quality",
    columns: [
      { key: "issue", header: "Issue", type: "string" },
      { key: "count", header: "RFIs", type: "int" },
      { key: "numbers", header: "RFI numbers", type: "string" },
    ],
    rows: dataQualityLines(data?.dataQuality).map((l) => ({
      issue: l.text,
      count: l.count,
      numbers: l.numbers.join(", ") + (l.more ? ` and ${l.more} more` : ""),
    })),
  });
  return sheets;
}

export function dashboardFileName(project, scopeName, stamp) {
  return exportFileName("Dashboard", `${project || "project"}_${scopeName || "All"}`, null, stamp);
}

/** Excel cell value: numbers as numbers, dates as real dates (UTC day), blanks empty. */
export function dashboardCell(value, type) {
  if (value === null || value === undefined || value === "") return null;
  if (type === "int") return Number.isFinite(Number(value)) ? Number(value) : null;
  if (type === "date") {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value));
    return m ? new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])) : String(value);
  }
  if (type === "datetime") return formatDateTime(value);
  return String(value);
}

export function buildDashboardWorkbook(Excel, sheets, exportedAt = new Date()) {
  const wb = new Excel.Workbook();
  wb.creator = "CA Document Manager";
  wb.created = exportedAt;
  for (const sheet of sheets) {
    const ws = wb.addWorksheet(sheet.name, { views: [{ state: "frozen", ySplit: 1 }] });
    ws.columns = sheet.columns.map((c) => ({
      header: c.header,
      key: c.key,
      width: Math.min(Math.max(String(c.header).length + 2, c.key === "title" || c.key === "value" ? 40 : 12), 60),
    }));
    ws.getRow(1).font = { bold: true };
    for (const row of sheet.rows) {
      const values = {};
      for (const c of sheet.columns) values[c.key] = dashboardCell(row?.[c.key], c.type);
      const added = ws.addRow(values);
      for (const c of sheet.columns) if (c.type === "date" && values[c.key] instanceof Date) added.getCell(c.key).numFmt = "mm/dd/yyyy";
    }
  }
  return wb;
}

/** Header subtitle part: "Data as of 12/04/2026 12:03 PM PT" (Pacific), or "never synced". */
export function dataAsOfText(at) {
  return at ? `Data as of ${formatDateTime(at)}` : "Data as of: never synced";
}

// Data-quality lines the detail rows can answer per RFI (the line's `numbers` are capped at 50).
const RECEIVED_REASON_PREFIX = {
  historyUnread: "Received date estimated",
  legacyRule: "Received date from the earlier received rule",
  ruleNotInHistory: "Received date is the rule's fallback date",
};
const DQ_ROW_TESTS = {
  noReceivedDate: (r) => !r.received,
  waitingSinceUnknown: (r) => !!r.awaitingNya && !r.waitingSince,
  ...Object.fromEntries(
    Object.entries(RECEIVED_REASON_PREFIX).map(([k, p]) => [k, (r) => typeof r.receivedReason === "string" && r.receivedReason.startsWith(p)])
  ),
};

/**
 * "Show all" rows of one data-quality line from the detail rows: by the RFI's own reason where
 * the rows carry it; otherwise the (capped) number list, with a loud note when it was cut.
 * -> {rows, note}
 */
export function dataQualityRows(line, rfis) {
  const all = rfis || [];
  const test = DQ_ROW_TESTS[line.key];
  if (test) return { rows: all.filter(test), note: "" };
  const set = new Set(line.numbers || []);
  const rows = all.filter((r) => set.has(r.number));
  const note = line.more > 0 ? `Showing the first ${set.size} of ${line.count} RFIs.` : "";
  return { rows, note };
}
