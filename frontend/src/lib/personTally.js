// The "Engr" tally strip above the table (people-directory Task 9b): which columns it counts,
// the per-view column picks (localStorage, column ids only) and its words. The counts are
// GET /views/{v}/column-tally (backend/app_internal.py); RFI ids there only feed the table
// filter, never the screen.

import { dueColumnName } from "@/lib/dashboard";

const PICK_PREFIX = "cadocmgr.tally.";
const STATUS_DEFAULT_NAME = "nya status";

const fold = (s) => String(s ?? "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/\s+/g, " ").trim().toLowerCase();
const live = (c) => c && !c.archivedAt;
const sameTime = (a, b) => {
  const x = Date.parse(a ?? "");
  const y = Date.parse(b ?? "");
  return Number.isNaN(x) || Number.isNaN(y) ? a === b : x === y;
};
/**
 * The server's `internal_columns.may_list`: project scope, or view scope owned by this very view
 * (same id and, when the view says when it was created, the same creation time: a view recreated
 * under the same id is another view).
 */
const listable = (c, viewId, viewCreatedAt) =>
  c.scope === "project" ||
  (c.scope === "view" && c.viewId === viewId && (viewCreatedAt == null || sameTime(c.viewCreatedAt, viewCreatedAt)));

/**
 * The columns the strip can count on a view: {person: [...], status: [...]} in column order.
 * `skip`: column ids the server refused for this view (dropped until the view changes).
 */
export function tallyColumns(columns, viewId, viewCreatedAt = null, skip = null) {
  const all = (columns || []).filter(
    (c) => live(c) && listable(c, viewId, viewCreatedAt) && (c.itemKind ?? "rfi") === "rfi" && !skip?.has(c.id)
  );
  return {
    person: all.filter((c) => c.type === "person"),
    status: all.filter((c) => c.type === "choice"),
  };
}

const pickKey = (projectId, viewId) => `${PICK_PREFIX}${projectId}.${viewId}`;

/** The remembered picks of a view: {person, status} (column ids; missing = default). */
export function readPicks(projectId, viewId, storage = globalThis.localStorage) {
  try {
    const got = JSON.parse(storage?.getItem(pickKey(projectId, viewId)) || "null");
    return { person: typeof got?.person === "string" ? got.person : null, status: typeof got?.status === "string" ? got.status : null };
  } catch {
    return { person: null, status: null };
  }
}

export function writePicks(projectId, viewId, picks, storage = globalThis.localStorage) {
  try {
    storage?.setItem(pickKey(projectId, viewId), JSON.stringify({ person: picks.person ?? null, status: picks.status ?? null }));
  } catch {
    // a full or blocked storage only loses the pick
  }
}

/**
 * The columns to count: the remembered pick when still there, else the first Person column and
 * the first Choice column named "NYA status" (status "" = none picked: the strip offers a
 * select). `status` "none" remembers an explicit "don't count".
 */
export function resolvePicks(cols, picks) {
  const person = cols.person.some((c) => c.id === picks.person) ? picks.person : cols.person[0]?.id ?? "";
  let status;
  if (picks.status === "none") status = "";
  else if (cols.status.some((c) => c.id === picks.status)) status = picks.status;
  else status = cols.status.find((c) => fold(c.name) === STATUS_DEFAULT_NAME)?.id ?? "";
  return { person, status };
}

/** A person chip's short text: initials, else the label ("SCHUFF" stays whole). */
export function chipShort(entry) {
  return String(entry?.initials || "").trim() || String(entry?.label || "");
}

/** A person chip's visible count: "26 (7 late)", "9". */
export function chipCount(entry) {
  const n = entry?.awaiting ?? 0;
  return entry?.overdue ? `${n} (${entry.overdue} late)` : String(n);
}

/** Status words after a name: "(inactive)", "(left NYA)", "" (mirrors people.js displaySuffix). */
export function statusMarker(status) {
  if (status === "inactive" || status === "firm_inactive") return "(inactive)";
  if (status === "former") return "(left NYA)";
  return "";
}

/** The chip button's accessible name: "Ana Garcia (AG): 12 awaiting, 3 overdue. Show these RFIs". */
export function chipName(entry, noun = "RFIs") {
  const marker = statusMarker(entry?.status);
  const who = [entry?.label, marker].filter(Boolean).join(" ");
  const over = entry?.overdue ? `, ${entry.overdue} overdue` : "";
  return `${who}: ${entry?.awaiting ?? 0} awaiting${over}. Show these ${noun}`;
}

/** The late button's accessible name, with its visible words: "Ana Zhou (AZ): 1 late (overdue). Show these RFIs". */
export function chipLateName(entry, noun = "RFIs") {
  const marker = statusMarker(entry?.status);
  const who = [entry?.label, marker].filter(Boolean).join(" ");
  return `${who}: ${entry?.overdue ?? 0} late (overdue). Show these ${noun}`;
}

const days = (n) => `${n} ${n === 1 ? "day" : "days"}`;

/** The headline's numbers; null without a person part. `awaiting` = the group less what others hold. */
export function headlineParts(data) {
  const person = data?.person;
  if (!person) return null;
  const total = data.groupTotal ?? 0;
  return {
    total,
    awaiting: total - (person.answeredWaiting?.count ?? 0),
    overdue: person.overdue?.count ?? 0,
    oldestDays: person.overdue?.oldestDays ?? null,
    dueName: dueColumnName(data.overdueBy),
  };
}

/** "17 overdue (past Due (ACC), oldest 36 days)". */
export const overdueWords = (n, dueName, oldestDays) => `${n} overdue (past ${dueName}, oldest ${days(oldestDays)})`;

/** A row's tag: "1 day late", "36 days late". */
export const daysLateWords = (d) => `${days(d)} late`;

/**
 * Rows of the overdue filter with their own `_daysLate`, worst first (ties and rows without a
 * count keep their order, after the late ones). No map: the same array back.
 */
export function withDaysLate(rows, daysLate) {
  if (!daysLate) return rows;
  const tagged = [];
  const rest = [];
  for (const r of rows) {
    const d = daysLate[String(r?.id)];
    if (Number.isInteger(d)) tagged.push({ ...r, _daysLate: d });
    else rest.push(r);
  }
  return [...tagged.sort((x, y) => y._daysLate - x._daysLate), ...rest];
}

export const OVERDUE_FILTER_KEY = "overdue";

/** Days late per row id of the strip's overdue summary. */
export const daysLateFor = (data) => data?.person?.overdue?.daysLate ?? {};

/** The days late of just these row ids (a chip's overdue RFIs). */
export function daysLateSubset(data, ids) {
  const all = daysLateFor(data);
  return Object.fromEntries((ids || []).filter((id) => id in all).map((id) => [id, all[id]]));
}

/** The visible filter pill: "Filtered: AG (12)". */
export function filterPillText(filter) {
  return `Filtered: ${filter.short} (${filter.ids.length})`;
}

export function shownText(n, noun = "RFIs") {
  return `${n} ${n === 1 ? noun.replace(/s$/, "") : noun} shown`;
}

/**
 * A status line: "NYA status: Ready for PM review 4 · No status 31" parts, as {key, label, count,
 * ids}. Keys are typed ("s:o:<server key>", "s:unknown", "s:none"): an option labelled "No
 * status" or two "(retired)" labels never share one.
 */
export function statusParts(status) {
  if (!status) return [];
  const out = (status.options || [])
    .filter((o) => o.count > 0 || !o.retired)
    .map((o, i) => ({ key: `s:o:${o.key ?? i}`, label: o.retired ? `${o.label} (retired)` : o.label, count: o.count, ids: o.rfiIds || [] }));
  if (status.unknown?.count) out.push({ key: "s:unknown", label: status.unknown.label || "Unknown option", count: status.unknown.count, ids: status.unknown.rfiIds || [] });
  out.push({ key: "s:none", label: status.noValue?.label || "No status", count: status.noValue?.count ?? 0, ids: status.noValue?.rfiIds || [] });
  return out;
}

/**
 * The person chips in the server's order, then Unknown person and Unassigned (when they hold
 * RFIs). A person's key is the answer's local key ("p:p1"; no person id is sent), so a filter
 * follows a person across answers by `match` (label + initials), never by key.
 */
export function personChips(person) {
  if (!person) return [];
  const chips = (person.people || []).map((p, i) => ({ ...p, key: `p:${p.key ?? i}`, match: `${p.label}\u0000${p.initials || ""}` }));
  if (person.unknown && (person.unknown.awaiting || person.unknown.answeredWaiting)) chips.push({ ...person.unknown, key: "unknown", initials: "" });
  if (person.unassigned && (person.unassigned.awaiting || person.unassigned.answeredWaiting)) chips.push({ ...person.unassigned, key: "unassigned", initials: "" });
  return chips;
}

/** Some RFI is under two chips (a team): the footnote says it counts for both. */
export function sharedRfis(chips) {
  const ids = (chips || []).flatMap((c) => c.rfiIds || []);
  return new Set(ids).size < ids.length;
}

/** The request a tally answer belongs to: the view and the counted columns. */
export const tallyScope = (viewId, chosen) => `${viewId}\u0000${chosen?.person || ""}\u0000${chosen?.status || ""}`;

/**
 * The RFI ids a filter stands for in fresh counts (`key`: "p:<local key>" (followed by `match`)
 * | "unknown" | "unassigned" | "answered" | "s:..."), null when that entry is gone or the
 * counts are for another view / column pick (`scope`).
 */
export function filterIds(data, filter) {
  if (filter.scope != null && data?.scope != null && filter.scope !== data.scope) return null;
  if (filter.key === "answered") return data?.person?.answeredWaiting?.count ? data.person.answeredWaiting.rfiIds : null;
  if (filter.key === OVERDUE_FILTER_KEY) return data?.person?.overdue?.count ? data.person.overdue.rfiIds : null;
  if (filter.key.startsWith("s:")) {
    const part = statusParts(data?.status).find((p) => p.key === filter.key);
    return part && part.count ? part.ids : null;
  }
  const chips = personChips(data?.person);
  const found = filter.key.startsWith("p:") ? chips.filter((c) => c.key.startsWith("p:") && c.match === filter.match) : chips.filter((c) => c.key === filter.key);
  if (found.length !== 1) return null;
  const chip = found[0];
  const ids = filter.overdue ? chip.overdueIds : chip.rfiIds;
  return ids?.length ? ids : null;
}

export const TEAM_FOOTNOTE = "An RFI with two engineers counts for both.";
/** The strip's open / closed choice, per user in this browser (lib/uiPrefs; closed by default). */
export const TALLY_OPEN_PREF = "tally-open";
/** The toggle that opens the chips: "Engineers" with a Person column, else the status counts. */
export const tallyToggleText = (hasPerson) => (hasPerson ? "Engineers" : "Status counts");
export const ANSWERED_WORDS = (n) => `+ ${n} answered, waiting on others`;
export const COUNT_STATUS_PROMPT = "Count a status column";
export const TALLY_FAILED = "The counts couldn't be loaded.";
export const TALLY_PREPARING = "Preparing the counts…";
/** The (i) text; `overdueBy` = the tally answer's (the project's "Overdue by"). */
export const tallyInfo = (overdueBy) =>
  "Counts the RFIs this view lists under \"With NYA now\". Awaiting = NYA has not answered since the RFI last came to NYA; " +
  `overdue = awaiting and past ${overdueBy === "review_time" ? "NYA due (calculated)" : "Due (ACC)"}. ` +
  "A re-assignment back to NYA without leaving \"With NYA now\" is not seen as a new start.";
export const TALLY_INFO = tallyInfo("acc");
