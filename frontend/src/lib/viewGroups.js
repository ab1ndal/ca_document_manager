// View groups (conditions mode): which part of a view's RFIs NYA took part in is shown — with
// NYA now, open with others, closed, or all of them. The URL's `?show=` carries the choice
// (absent = the default); the rows request carries it as `group`. Words for the counts and the
// coverage notices live here so the page, the switch and the export say the same thing.

import { DEFAULT_KIND, countWords } from "./itemKinds.js";

export const DEFAULT_GROUP = "with_nya";

export const GROUPS = [
  { key: "with_nya", label: "With NYA now" },
  { key: "open_other", label: "Open, with others" },
  { key: "closed", label: "Closed" },
  { key: "all", label: "All" },
];

const URL_PARAM = "show";

const byKey = new Map(GROUPS.map((g) => [g.key, g]));

export const isGroup = (key) => typeof key === "string" && byKey.has(key);

/** The group to show: the URL's `?show=` when it names one, else the default. */
export function groupFromUrl(search) {
  const key = new URLSearchParams(search || "").get(URL_PARAM);
  return isGroup(key) ? key : DEFAULT_GROUP;
}

/** `search` with `?show=` set to `key`; the default (or an unknown key) removes it. */
export function searchWithGroup(search, key) {
  const params = new URLSearchParams(search || "");
  if (isGroup(key) && key !== DEFAULT_GROUP) params.set(URL_PARAM, key);
  else params.delete(URL_PARAM);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

/** Adds `group` to request params only when it is a known, non-default group. */
export function setGroupParam(params, group) {
  if (isGroup(group) && group !== DEFAULT_GROUP) params.set("group", group);
}

/** A view request's query string ("?..." or ""): search text, columns' fields, group. */
export function viewQuery(q, fields, group) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (fields && fields.length) params.set("fields", fields.join(","));
  setGroupParam(params, group);
  const qs = params.toString();
  return qs ? `?${qs}` : "";
}

export const count = (n) => Number(n ?? 0).toLocaleString("en-US");
const one = (n) => Number(n) === 1;
export const rfis = (n) => (one(n) ? "1 RFI" : `${count(n)} RFIs`);

/** "1 RFI", "3 submittals": a count of a kind's items in running text. */
export const itemsCount = (n, kind = DEFAULT_KIND) => countWords(kind, n);

export const groupCountText = (n, kind = DEFAULT_KIND) => `${itemsCount(n, kind)} NYA took part in`;

export const coverageText = (n) => `${rfis(n)} not checked yet — closed RFIs NYA took part in may be missing`;

export const goneText = (n) => `${rfis(n)} NYA took part in ${one(n) ? "is" : "are"} no longer in ACC`;

export const detailWaitingText = (n) =>
  `${count(n)} closed ${one(n) ? "RFI" : "RFIs"} waiting for a refresh — the next syncs re-read them.`;

// GET /coverage/unlisted failed: said quietly (the view itself is fine), never dropped
export const UNLISTED_FAILED_TEXT = "Couldn't check RFIs outside views";
export const unlistedText = (n) => `${rfis(n)} NYA took part in ${one(n) ? "isn't" : "aren't"} in any view`;

// Another kind's coverage notices (GET rows `coverage.detailUnread`, managers' `notices`):
// `source` = the project's source name for that kind (e.g. "ACC"), never hard-coded here.
const from = (source) => source || "the source";
export const detailUnreadText = (n, kind) => `${itemsCount(n, kind)} not read yet`;
export const detailFailingText = (n, kind, source) => `${itemsCount(n, kind)} could not be read from ${from(source)}`;
export const filesFailingText = (n, kind) => `The files of ${itemsCount(n, kind)} could not be listed`;
export const goneFromSourceText = (n, kind, source) =>
  `${itemsCount(n, kind)} NYA took part in ${one(n) ? "is" : "are"} gone from ${from(source)}`;
export const companyUnknownText = (kind) =>
  `Only ${countWords(kind, 2).replace(/^2 /, "")} assigned to the connected person are matched; add NYA's company or role in setup`;

export const ungroupedText = (n) => `${rfis(n)} not sorted into a group yet — missing from every group until the next full sync`;

/**
 * The group an export follows and names: the group the shown rows came from (the response's,
 * else the asked one) when the response has groups; null otherwise.
 */
export const exportGroupOf = (groupCounts, data, asked) => (groupCounts ? data?.group || asked || null : null);

const groupOf = (key) => byKey.get(key) ?? byKey.get(DEFAULT_GROUP);

/** The group's name for an export's header row. */
export const exportGroupLabel = (key) => groupOf(key).label;

/** The group's name for an export file name: "With_NYA_now", "Open_with_others", ... */
export const exportGroupSlug = (key) =>
  groupOf(key)
    .label.replace(/[^A-Za-z0-9]+/g, "_")
    .replace(/^_|_$/g, "");

const KEYS = GROUPS.map((g) => g.key);

/**
 * The group a key press moves to from `current` (radio-group keys: arrows wrap, Home/End
 * jump), or null for any other key.
 */
export function nextGroupKey(current, key) {
  const i = Math.max(0, KEYS.indexOf(current));
  const n = KEYS.length;
  switch (key) {
    case "ArrowRight":
    case "ArrowDown":
      return KEYS[(i + 1) % n];
    case "ArrowLeft":
    case "ArrowUp":
      return KEYS[(i - 1 + n) % n];
    case "Home":
      return KEYS[0];
    case "End":
      return KEYS[n - 1];
    default:
      return null;
  }
}
