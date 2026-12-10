// Pure helpers for the RFI detail panel (GET /api/projects/{id}/rfis/{rfiId}).
// Names come from the same lookups as the table; ids are never returned for display.
import { formatCalendarDate, formatDate, formatDateTime } from "./dates.js";
import { formatLookupValue, humanize, listLabel, matchedByLabel, reasonLabel, statusLabel } from "./labels.js";
import { NAME_MISSING_HINT, UNNAMED_FIELD, fieldLabel } from "./fieldCatalog.js";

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

/**
 * The detail panel's chip under a due date: a due state (`dueState`) only while the RFI is
 * awaiting NYA (`awaiting` = the server's `nyaAwaiting`: "With NYA now" and NYA has not
 * answered this round, the dashboard's and the "is overdue" rule's gate); once NYA answered,
 * a neutral "Answered <date>" when `respondedAt` (Responded by NYA) is known, else none.
 * `awaiting` unknown (detail not loaded yet) -> no chip, never a guess.
 * -> {kind: "overdue"|"today"|"upcoming"|"answered", text} or null.
 */
export function nyaDueChip({ status, dueDate, awaiting, respondedAt }, now = new Date()) {
  if (awaiting === true) return dueState({ status, dueDate }, now);
  if (awaiting === false && respondedAt) {
    return { kind: "answered", text: `Answered ${formatDate(respondedAt)}` };
  }
  return null;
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

// people ACC keeps only for the RFI's current review round (the server blanks the same on an
// earlier round's table row: assignedTo, coReviewers, and answeredBy with answeredAt)
export const CURRENT_ROUND_PEOPLE = new Set(["assignedTo", "coReviewers", "answeredBy"]);

/**
 * People by role -> [{label, value}]; names from lookups, unknown -> neutral text.
 * `earlierRound`: the panel shows an earlier review round, so the current-round-only roles
 * come back as `{label, value: null, earlierRound: true}` (shown as a blank with the reason).
 */
export function peopleRows(rfi, people, { earlierRound = false } = {}) {
  return PEOPLE_FIELDS.flatMap(([key, label, type]) => {
    if (earlierRound && CURRENT_ROUND_PEOPLE.has(key)) return [{ label, value: null, earlierRound: true }];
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

/**
 * Type, workflow fields and the server's labelled custom fields -> [{label, value, unnamed?, hint?}].
 * A custom field without a name keeps its neutral label ("Unnamed field 2"), is marked
 * `unnamed` with the hint for its badge, and is never left out; date fields read MM/DD/YYYY.
 * A label that is an id (never expected) reads "Unnamed field".
 */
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
    if (!f || isEmpty(f.value)) continue;
    const label = fieldLabel({ name: f.label, nameSource: f.nameSource }); // never an id; "Unnamed field" if unusable
    const value = f.type === "date" ? formatCalendarDate(f.value) : String(f.value);
    const row = { label, value };
    if (f.unnamed || label === UNNAMED_FIELD) Object.assign(row, { unnamed: true, hint: NAME_MISSING_HINT });
    rows.push(row);
  }
  return rows;
}

/** The dates we store, as a short history (time order); shown until a sync has read the ACC activity log. */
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

/**
 * The note shown in place of the comment list. `comments` is the synced list, or null when a
 * sync has not read this RFI's comments yet (then say how many ACC has instead of hiding them).
 */
export function commentsNote(rfi, comments) {
  if (Array.isArray(comments)) return comments.length ? "" : "No comments.";
  if (rfi?.commentsCount === undefined || rfi?.commentsCount === null) return "No comments synced yet.";
  const n = Number(rfi.commentsCount) || 0;
  if (n === 0) return "No comments.";
  return `${plural(n, "comment")} in ACC — ${n === 1 ? "it appears" : "they appear"} here after the next sync.`;
}

function changeValue(value, kind) {
  if (value === null || value === undefined || value === "") return "";
  if (kind === "status") return statusLabel(value);
  if (kind === "enum") return enumText(value); // same words as the Details section
  if (kind === "date") return formatCalendarDate(value);
  if (kind === "datetime") return formatDateTime(value);
  return String(value);
}

/** One activity change ({field, kind, from, to}; the server already resolved ids) as a short sentence. */
export function changeText(change) {
  if (!change?.field) return "";
  const from = changeValue(change.from, change.kind);
  const to = changeValue(change.to, change.kind);
  if (!from && to) return `${change.field} set to ${to}`;
  if (from && !to) return `${change.field} cleared (was ${from})`;
  if (!from && !to) return String(change.field);
  return `${change.field}: ${from} → ${to}`;
}

/** The first `limit` items unless expanded; a single extra item is shown rather than hidden. */
export function collapse(list, expanded, limit) {
  const items = Array.isArray(list) ? list : [];
  if (expanded || items.length <= limit + 1) return { shown: items, hidden: 0 };
  return { shown: items.slice(0, limit), hidden: items.length - limit };
}

const BUCKETS = ["review", "items", "rejected"];

/** The RFI's current row and bucket in a loaded view (rows move after a decision). */
export function findPlacement(data, id) {
  if (!data || !id) return null;
  for (const bucket of BUCKETS) {
    const row = (data[bucket] || []).find((r) => r?.id === id);
    if (row) return { bucket, row };
  }
  return null;
}

/**
 * Where the RFI sits in the view and why, in plain words, plus the decisions on offer:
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
    place = "Rejected from this view";
    actions = ["undo"];
  } else if (row.decision === "accepted") {
    place = "Accepted into this view";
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

/**
 * Why a view lists the RFI: NYA's first sighting (`involvement` of GET /rfis/{id}). Seen in
 * ACC's current data ("first seen <date> in ACC") or read from its history ("first seen <date> in
 * the RFI's history"), so a wrong sighting can be judged.
 * Null when the RFI carries no mark (legacy projects, or not taken part in).
 */
export function involvementText(involvement) {
  const since = involvement?.since ? formatDate(involvement.since) : "";
  if (!since) return null;
  const where = involvement.source === "history" ? "in the RFI's history" : "in ACC";
  return `Why it's here: NYA took part — first seen ${since} ${where}`;
}

// ---------------------------------------------------------------- review rounds (reopened RFIs)
// A reopened RFI's detail carries `rounds` ([{round, label, startedAt, endsAt, receivedByNyaAt,
// nyaPart, isCurrent}]) and `focusRound` (the row the panel opened on); an RFI never reopened
// carries neither, and the panel reads as before.

/** The detail's review rounds, newest first (as the submittal panel's revisions); [] when none. */
export function roundsNewestFirst(rounds) {
  if (!Array.isArray(rounds)) return [];
  return rounds
    .filter((r) => r && Number.isInteger(r.round))
    .slice()
    .sort((a, b) => b.round - a.round);
}

/** The round with number `n` of the detail's rounds, else null. */
/** `wantRound` of an RFI opened by number without a round (Find, a `?rfi=` link): the
 *  newest round NYA took part in, not round 1. */
export const CURRENT_ROUND = "current";

/** The newest round of the detail's `rounds` NYA took part in (its row is listed), or null. */
export function latestNyaRound(rounds) {
  if (!Array.isArray(rounds)) return null;
  return [...rounds].filter((r) => r?.nyaPart && Number.isInteger(r.round))
    .sort((a, b) => b.round - a.round)[0] ?? null;
}

export function roundOfDetail(rounds, n) {
  if (!Array.isArray(rounds) || !Number.isInteger(n)) return null;
  return rounds.find((r) => r?.round === n) ?? null;
}

/**
 * The responses of each round: {round number -> responses newest first}. A response belongs to
 * the round its `createdAt` falls in, [startedAt, endsAt) (round 1 from the start, the current
 * round with no end); one without a readable time goes to the current round, so none is lost.
 */
export function responsesByRound(responses, rounds) {
  const list = roundsNewestFirst(rounds);
  const out = new Map(list.map((r) => [r.round, []]));
  if (!list.length) return out;
  const latest = list[0].round;
  for (const resp of Array.isArray(responses) ? responses : []) {
    const at = time(resp?.createdAt) ?? time(resp?.updatedAt);
    const home = at === null
      ? latest
      : (list.find((r) => (time(r.startedAt) ?? -Infinity) <= at && at < (time(r.endsAt) ?? Infinity))?.round ?? latest);
    out.get(home).push(resp);
  }
  for (const [k, v] of out) out.set(k, sortResponses(v));
  return out;
}

/**
 * The round to copy NYA values from into round `focus`: the highest earlier round NYA took
 * part in (`nyaPart`: it has a row of its own), else null (round 1, or none earlier). The
 * server picks its source the same way and names it (`fromRound`).
 */
export function previousNyaRound(rounds, focus) {
  if (!Array.isArray(rounds) || !Number.isInteger(focus) || focus < 2) return null;
  let best = null;
  for (const r of rounds) {
    if (!r?.nyaPart || !Number.isInteger(r.round) || r.round >= focus) continue;
    if (!best || r.round > best.round) best = r;
  }
  return best;
}

/** "Reopened Sep 8, 2026" (a later round's start) or "" (round 1, or no known start). */
export function roundStartText(round) {
  if (!round || round.round < 2 || !round.startedAt) return "";
  return `Reopened ${formatDate(round.startedAt)}`;
}
