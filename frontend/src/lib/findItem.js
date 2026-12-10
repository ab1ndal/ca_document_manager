// "Find RFI" / "Find submittal" by number: GET /<kind path>/find (stored items of the project,
// open or closed) and the `?rfi=` / `?submittal=` deep link. Results carry the item id only to
// open the detail panel; it is never shown. Every word comes from the kind (`KIND_UI`).
import { AuthError } from "./api.js";
import { DEFAULT_KIND, kindUi, normalizeKind, splitRevision, splitRound } from "./itemKinds.js";
import { describeSetupError } from "./setup.js";

export const findPath = (text, kind = DEFAULT_KIND) =>
  `/${kindUi(kind).path}/find?number=${encodeURIComponent(String(text ?? "").trim())}`;

/** The matches of a find answer: RFIs come as `rfis`, other kinds as `items`. */
export function foundItems(res) {
  if (Array.isArray(res?.rfis)) return res.rfis;
  return Array.isArray(res?.items) ? res.items : [];
}

// neutral submittal states (backend submittal_rules.STATES) as the table shows them
const STATE_WORDS = {
  draft: "Draft",
  awaiting_submission: "Waiting for submission",
  submitted: "Submitted",
  in_review: "In review",
  reviewed: "Reviewed",
  closed: "Closed",
  superseded: "Superseded",
  void: "Void",
  unknown: "Other",
};

/** A result's status line: the RFI status, or a submittal state in words (never a code). */
export const resultStatus = (r) => r?.status ?? STATE_WORDS[r?.state] ?? (r?.state ? STATE_WORDS.unknown : "");

/** The result to open at once: only a single match (several -> the list to pick from). */
export const directPick = (items) => (Array.isArray(items) && items.length === 1 ? items[0] : null);

/** Arrow-key step through `count` options from `index` (-1 = none yet), wrapping. */
export function stepActive(index, delta, count) {
  if (!count) return -1;
  if (index < 0) return delta > 0 ? 0 : count - 1;
  return (index + delta + count) % count;
}

export const noMatchText = (text, kind = DEFAULT_KIND) =>
  `No ${kindUi(kind).countOne} numbered “${String(text ?? "").trim()}”.`;

const BAD_NUMBER = {
  rfi: "Type an RFI number, e.g. 02027.",
  submittal: "Type a submittal number, e.g. 033100-01.",
};

/** A failed search in words: a bad number, else the app's shared error words. */
export function findErrorText(err, kind = DEFAULT_KIND) {
  if (err?.status === 400) return BAD_NUMBER[normalizeKind(kind)];
  if (err instanceof AuthError) return "Your sign-in has expired — please sign in again.";
  return describeSetupError(err, "Couldn't search right now — try again.");
}

// the submittal deep link's revision (`?submittal=03 30 00-12&rev=2`) and the RFI deep link's
// review round (`?rfi=4487.1&round=2`: a reopened RFI's later round; round 1 has none)
const REV_PARAM = "rev";
const ROUND_PARAM = "round";
const revParamOf = (params) => {
  const raw = (params.get(REV_PARAM) || "").trim();
  return /^\d{1,4}$/.test(raw) ? Number(raw) : null;
};
const roundParamOf = (params) => {
  const raw = (params.get(ROUND_PARAM) || "").trim();
  return /^[1-9]\d{0,2}$/.test(raw) ? Number(raw) : null;
};

/**
 * The kind's deep-link number (`?rfi=` / `?submittal=`), "" when absent. A submittal link's
 * `rev` comes back as the typed form "<number> rev <r>", an RFI link's `round` (2 or more) as
 * "<number> round <n>" (what Find accepts).
 */
export function readItemParam(search, kind = DEFAULT_KIND) {
  const params = new URLSearchParams(search || "");
  const number = (params.get(kindUi(kind).urlParam) || "").trim();
  if (!number) return number;
  if (normalizeKind(kind) === DEFAULT_KIND) {
    const round = roundParamOf(params);
    return round !== null && round > 1 ? `${number} round ${round}` : number;
  }
  const rev = revParamOf(params);
  return rev === null ? number : `${number} rev ${rev}`;
}

/**
 * `search` with the kind's deep-link number set (or removed when empty), other params kept; a
 * submittal's `revision` (an integer) as `rev`, an RFI's review `round` (2 or more; round 1 is
 * the RFI's own link) as `round`, each removed with the number or when not given.
 */
export function searchWithItem(search, number, kind = DEFAULT_KIND, revision = null, round = null) {
  const params = new URLSearchParams(search || "");
  const value = String(number ?? "").trim();
  const name = kindUi(kind).urlParam;
  if (value) params.set(name, value);
  else params.delete(name);
  if (normalizeKind(kind) !== DEFAULT_KIND) {
    if (value && Number.isInteger(revision) && revision >= 0) params.set(REV_PARAM, String(revision));
    else params.delete(REV_PARAM);
  } else if (value && Number.isInteger(round) && round > 1) {
    params.set(ROUND_PARAM, String(round));
  } else {
    params.delete(ROUND_PARAM);
  }
  const out = params.toString();
  return out ? `?${out}` : "";
}

/**
 * Set (or with "" remove) the kind's deep-link number in the address bar, without a history
 * entry; with a submittal's `revision` or an RFI's review `round` (`searchWithItem`).
 */
export function writeItemParam(number, kind = DEFAULT_KIND, revision = null, round = null) {
  const { pathname, search, hash } = window.location;
  window.history.replaceState({}, "", `${pathname}${searchWithItem(search, number, kind, revision, round)}${hash}`);
}

/**
 * What Find sends and the revision / round it asks for: a submittal's "03 30 00-12 rev 2"
 * searches "03 30 00-12" and asks for rev 2; an RFI's "4487.1 round 2" (or the row's name
 * "4487.1 (reopened)") searches "4487.1" and asks for round 2 (`round`, only then); other text
 * is searched as typed.
 */
export function findQuery(text, kind = DEFAULT_KIND) {
  const q = String(text ?? "").trim();
  if (normalizeKind(kind) === DEFAULT_KIND) {
    const { number, round } = splitRound(q);
    return round === null ? { number: q, revision: null } : { number, revision: null, round };
  }
  return splitRevision(q);
}
