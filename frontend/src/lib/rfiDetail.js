// Pure helpers for the RFI detail panel (GET /api/projects/{id}/rfis/{rfiId}).
// Names come from the same lookups as the table; ids are never returned for display.
import { formatLookupValue, humanize, listLabel, matchedByLabel, reasonLabel } from "./labels.js";

const DAY_MS = 86400000;
const TZ = "America/Los_Angeles";
const CALENDAR_DAY = /^(\d{4})-(\d{2})-(\d{2})/;

/** Project-relative path (use with `api.forProject(id)`). */
export const rfiDetailPath = (rfiId) => `/rfis/${encodeURIComponent(rfiId)}`;

const isEmpty = (v) =>
  v === undefined || v === null || v === "" || (Array.isArray(v) && v.length === 0);

const time = (v) => {
  if (isEmpty(v)) return null;
  const t = new Date(v).getTime();
  return Number.isNaN(t) ? null : t;
};

const statusKey = (s) => String(s || "").toLowerCase();
const isFinished = (s) => ["closed", "void"].includes(statusKey(s));
/** Still waiting on an answer: open / open (rev. n) / submitted. */
const isPending = (s) => statusKey(s).startsWith("open") || statusKey(s) === "submitted";

/** Whole days the RFI has been open: openedAt (else createdAt) to closedAt (closed/void) or now. */
export function daysOpen(rfi, now = new Date()) {
  const start = time(rfi?.openedAt) ?? time(rfi?.createdAt);
  if (start === null) return null;
  const end = isFinished(rfi?.status) ? time(rfi?.closedAt) : now.getTime();
  if (end === null) return null;
  return Math.max(0, Math.floor((end - start) / DAY_MS));
}

const ptDayFmt = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ, year: "numeric", month: "numeric", day: "numeric",
});

/** Today's calendar day in PT as a UTC-midnight timestamp. */
function ptToday(now) {
  const p = Object.fromEntries(ptDayFmt.formatToParts(now).map((x) => [x.type, x.value]));
  return Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day));
}

const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/**
 * Due state against today in PT, while the RFI is pending. The due date is a calendar day
 * (ACC stores midnight UTC), so its UTC day is used as-is, like the table.
 * -> {kind: "overdue"|"today"|"upcoming", days?, text} or null.
 */
export function dueState(rfi, now = new Date()) {
  if (!isPending(rfi?.status)) return null;
  const m = typeof rfi?.dueDate === "string" ? CALENDAR_DAY.exec(rfi.dueDate) : null;
  if (!m) return null;
  const due = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  if (Number.isNaN(due)) return null;
  const diff = Math.round((due - ptToday(now)) / DAY_MS);
  if (diff < 0) return { kind: "overdue", days: -diff, text: `Overdue by ${plural(-diff, "day")}` };
  if (diff === 0) return { kind: "today", text: "Due today" };
  return { kind: "upcoming", days: diff, text: `Due in ${plural(diff, "day")}` };
}

const PEOPLE_FIELDS = [
  ["assignedTo", "Assigned to", "userList"],
  ["managerId", "Manager", "userId"],
  ["constructionManagerId", "Construction manager", "userId"],
  ["reviewers", "Reviewers", "userList"],
  ["coReviewers", "Co-reviewers", "userList"],
  ["architects", "Architects", "userList"],
  ["watchers", "Watchers", "userList"],
  ["createdBy", "Created by", "userId"],
  ["answeredBy", "Answered by", "userId"],
  ["closedBy", "Closed by", "userId"],
];

/** People by role -> [{label, value}]; names from lookups, unknown -> neutral text. */
export function peopleRows(rfi, people) {
  return PEOPLE_FIELDS.flatMap(([key, label, type]) => {
    const raw = rfi?.[key];
    if (isEmpty(raw)) return [];
    const value = formatLookupValue(raw, type, { people });
    return value ? [{ label, value }] : [];
  });
}

// ACC enum values that humanize() would word badly; anything else is humanized, never raw.
const ENUM_WORDS = { tbd: "TBD", na: "N/A", "n/a": "N/A" };
const enumText = (v) => ENUM_WORDS[String(v).toLowerCase()] ?? humanize(v);

const DETAIL_FIELDS = [
  ["priority", "Priority", enumText],
  ["discipline", "Discipline", listLabel],
  ["category", "Category", listLabel],
  ["costImpact", "Cost impact", enumText],
  ["scheduleImpact", "Schedule impact", enumText],
  ["reference", "Reference", String],
  ["locations", "Locations", listLabel],
  ["locationDescription", "Location details", String],
];

/** Type, workflow fields and the server's labelled custom fields -> [{label, value}]. */
export function detailRows(detail) {
  const rfi = detail?.rfi || {};
  const rows = [];
  if (detail?.typeName) rows.push({ label: "Type", value: String(detail.typeName) });
  for (const [key, label, fmt] of DETAIL_FIELDS) {
    if (isEmpty(rfi[key])) continue;
    const value = fmt(rfi[key]);
    if (value) rows.push({ label, value });
  }
  for (const f of detail?.customFields || []) {
    if (f?.label && !isEmpty(f.value)) rows.push({ label: String(f.label), value: String(f.value) });
  }
  return rows;
}

/** The dates we store, as a short history (time order). The full ACC activity log is not synced. */
export function historyRows(rfi, receivedByNyaAt) {
  const rows = [
    { label: "Created", at: rfi?.createdAt },
    { label: "Received by NYA", at: receivedByNyaAt },
    { label: "Answered", at: rfi?.answeredAt },
    { label: "Closed", at: rfi?.closedAt },
    { label: "Last updated", at: rfi?.updatedAt },
  ].filter((r) => time(r.at) !== null);
  return rows.sort((a, b) => time(a.at) - time(b.at));
}

const bestTime = (r) => Math.max(time(r?.updatedAt) ?? 0, time(r?.createdAt) ?? 0);

/** Responses newest first (same order as the table and the export). */
export function sortResponses(list) {
  return Array.isArray(list) ? [...list].sort((a, b) => bestTime(b) - bestTime(a)) : [];
}

/** {count, names, note}: stored file names, or a note when the folder was not read yet. */
export function attachmentSummary(rfi, names) {
  const list = Array.isArray(names) ? names : [];
  const count = Math.max(Number(rfi?.attachmentsCount) || 0, list.length);
  return { count, names: list, note: count > 0 && list.length === 0 ? "File names not synced yet." : "" };
}

/** Comments are not synced yet: say how many ACC has instead of hiding them. */
export function commentsNote(rfi) {
  const n = Number(rfi?.commentsCount) || 0;
  return n > 0 ? `${plural(n, "comment")} in ACC — not shown here yet.` : "";
}

const BUCKETS = ["review", "items", "rejected"];

/** The RFI's current row and bucket in a loaded increment view (rows move after a decision). */
export function findPlacement(data, id) {
  if (!data || !id) return null;
  for (const bucket of BUCKETS) {
    const row = (data[bucket] || []).find((r) => r?.id === id);
    if (row) return { bucket, row };
  }
  return null;
}

/**
 * Where the RFI sits in the increment and why, in plain words, plus the decisions on offer:
 * review -> Accept / Reject; accepted or rejected -> Undo; included automatically -> none
 * (the same choices as the Needs review list).
 */
export function reviewState(placement) {
  if (!placement?.row) return null;
  const { bucket, row } = placement;
  let place = "Included automatically";
  let actions = [];
  if (bucket === "review") {
    place = "Needs review";
    actions = ["accepted", "rejected"];
  } else if (bucket === "rejected") {
    place = "Rejected from this increment";
    actions = ["undo"];
  } else if (row.decision === "accepted") {
    place = "Accepted into this increment";
    actions = ["undo"];
  }
  return {
    placement: place,
    reason: reasonLabel(row.reason),
    matchedBy: matchedByLabel(row.matchedBy),
    stale: !!row.decisionStale,
    actions,
  };
}

/** Position of `id` in the list the panel was opened from, for Previous / Next. */
export function neighbors(list, id) {
  const rows = Array.isArray(list) ? list : [];
  const index = rows.findIndex((r) => r?.id === id);
  if (index < 0) return { index: -1, total: rows.length, prev: null, next: null };
  return {
    index,
    total: rows.length,
    prev: index > 0 ? rows[index - 1] : null,
    next: index < rows.length - 1 ? rows[index + 1] : null,
  };
}
