// The document kinds a project can show (each can be turned off per project; at least one stays
// on, see `enabledKinds` / `landingKind` in lib/kindLocation.js): the words,
// number key, export file prefix, URL parameter and table bits of each. Every noun a shared
// screen shows comes from here (through `useItemKind()`), never a hard-coded "RFI".
// A leaf module (no imports), so any lib file can read it without an import cycle.

const freeze = (o) => Object.freeze(o);

/** The label of every button that returns to the main table (the CA log, whatever kind it shows). */
export const BACK_TO_LOG = "Back to CA Log";

export const RFI = "rfi";
export const SUBMITTAL = "submittal";
// The default *parameter* of kind-neutral code (RFI URLs carry no `?kind=`), not the
// kind a project opens on: that is `landingKind(project)` (its first enabled kind).
export const DEFAULT_KIND = RFI;

export const KIND_UI = freeze({
  rfi: freeze({
    kind: RFI,
    noun: "RFI",
    nounPlural: "RFIs",
    // in running text ("3 RFIs"); the acronym keeps its capitals
    countOne: "RFI",
    countMany: "RFIs",
    numberKey: "customIdentifier",
    filePrefix: "RFI_Export",
    findLabel: "Find RFI",
    findPlaceholder: "e.g. 05887",
    // what the view search box matches (backend search keys per kind)
    searchMatches: "title, question and RFI#",
    urlParam: "rfi",
    // the project-relative route segment of the kind's items (/rfis/find, /rfis/{id})
    path: "rfis",
    noNumber: "No number",
    // today's REQUIRED_COLUMN_KEYS (lib/columnsPanel.js); pinned equal by itemKinds.test.js
    requiredColumns: freeze(["customIdentifier", "title", "question", "receivedByNyaAt", "respondedByNyaAt", "dueDate"]),
    // the row key the tint reads; row tints by its value (lower-cased, spaces as "_"), as
    // RFITable's tint; legend swatches use the same colours
    statusKey: "status",
    statusTint: freeze({
      open: freeze({ background: "#ecfdf5" }),
      openrev1: freeze({ background: "#fffbeb" }),
      openrev2: freeze({ background: "#fffbeb" }),
      // an earlier review round of a reopened RFI (as a superseded submittal revision)
      earlierround: freeze({ background: "#f1f5f9" }),
    }),
    legend: freeze([
      freeze({ label: "Open", swatch: "border-emerald-300 bg-emerald-50" }),
      freeze({ label: "Revision requested (Open Rev. 1/2)", swatch: "border-amber-300 bg-amber-50" }),
    ]),
    // shown only when the rows hold an earlier round (`legendFor`)
    earlierLegend: freeze({ label: "Earlier round: a reopened RFI's earlier review round; its newer round is its own row", swatch: "border-slate-300 bg-slate-100" }),
    // the row key that tells whether there are files to download
    downloadKey: "virtualFolderUrn",
    // the title of the group switch: what its counts count
    countsTitle: "Counts are RFIs NYA took part in",
  }),
  submittal: freeze({
    kind: SUBMITTAL,
    noun: "Submittal",
    nounPlural: "Submittals",
    countOne: "submittal",
    countMany: "submittals",
    numberKey: "number",
    filePrefix: "Submittal_Export",
    findLabel: "Find submittal",
    findPlaceholder: "e.g. 033100-01",
    searchMatches: "number, title, spec section and spec title",
    urlParam: "submittal",
    path: "submittals",
    noNumber: "No number",
    requiredColumns: freeze(["number", "title"]),
    // rows carry the state in words ("In review"): its tint key is the neutral state
    statusKey: "state",
    // neutral states (backend submittal_rules.STATES): in review = the live round (as an open
    // RFI), reviewed = back from review, waiting on the manager (as a revision requested),
    // superseded = an earlier revision row (slate-100; its record cells read slate-600, AA on it)
    statusTint: freeze({
      in_review: freeze({ background: "#ecfdf5" }),
      reviewed: freeze({ background: "#fffbeb" }),
      superseded: freeze({ background: "#f1f5f9" }),
    }),
    legend: freeze([
      freeze({ label: "In review", swatch: "border-emerald-300 bg-emerald-50" }),
      freeze({ label: "Reviewed, waiting on the manager", swatch: "border-amber-300 bg-amber-50" }),
      freeze({ label: "Superseded: an earlier revision of a submittal; its newer revision is its own row", swatch: "border-slate-300 bg-slate-100" }),
    ]),
    downloadKey: "attachmentsCount",
    // one table row per revision NYA took part in
    countsTitle: "Counts are submittal revisions NYA took part in; each revision is its own row",
  }),
});

export const ALL_KINDS = freeze(Object.keys(KIND_UI));

/** A known kind as given; anything else (unknown, empty, not a string) -> "rfi". */
export const normalizeKind = (kind) => (Object.hasOwn(KIND_UI, kind ?? "") ? kind : DEFAULT_KIND);

/** The words and table bits of a kind; an unknown kind falls back to RFIs. */
export const kindUi = (kind) => KIND_UI[normalizeKind(kind)];

/** "1 submittal", "2,968 submittals", "3 RFIs". */
export function countWords(kind, n) {
  const ui = kindUi(kind);
  const k = Number(n ?? 0);
  return `${k.toLocaleString("en-US")} ${k === 1 ? ui.countOne : ui.countMany}`;
}

/**
 * The name of a per-project browser cache entry (`projectKey(pid, name)`) for a kind: RFIs keep
 * today's name, so existing caches stay valid; another kind adds ":<kind>" ("views:submittal").
 */
export function kindCacheName(name, kind) {
  const k = normalizeKind(kind);
  return k === DEFAULT_KIND ? name : `${name}:${k}`;
}

/** The `kind=` request parameter of a kind ("kind=rfi", "kind=submittal"). */
export const kindParam = (kind) => `kind=${normalizeKind(kind)}`;

/** A row's tint under its kind (`statusTint`), or undefined: the status / state value folded. */
export function rowTint(kind, row) {
  const ui = kindUi(kind);
  const key = String(row?.[ui.statusKey] ?? "").toLowerCase().replace(/\s+/g, "_");
  return ui.statusTint[key];
}

/**
 * How a row is named anywhere in the UI (cells, lists, toasts, errors, file names). RFIs: the
 * number as today ("" without one); a later review round of a reopened RFI adds the server's
 * words ("4487.1 (reopened)", "4487.1 (reopened 2)"). A submittal revision row: the number + "rev" + its
 * revision ("03 30 00-12 rev 2", "No number rev 0"), so two rows of one submittal never read
 * alike; a row without a revision (an older answer) reads as its number. Never the row id.
 */
export function numberLabel(row, ui = KIND_UI[DEFAULT_KIND]) {
  const number = row?.[ui.numberKey];
  if (ui.kind === DEFAULT_KIND) {
    const suffix = roundSuffix(row);
    return suffix ? `${number || ui.noNumber}${suffix}` : number || "";
  }
  const rev = row?.revision;
  if (!Number.isInteger(rev) || rev < 0) return number || "";
  return `${number || ui.noNumber} rev ${rev}`;
}

/** An earlier revision row (the server's `isCurrentRevision: false`); never an RFI. */
export const isSuperseded = (row) => row?.isCurrentRevision === false;

/**
 * A review round row of a reopened RFI: its round (1-based) when the server sent one, else
 * null (an RFI never reopened carries no round keys).
 */
export const roundOf = (row) => (Number.isInteger(row?.round) && row.round >= 1 ? row.round : null);

/** An earlier review round row of a reopened RFI (the server's `isCurrentRound: false`). */
export const isEarlierRound = (row) => row?.isCurrentRound === false && roundOf(row) !== null;

/**
 * The words a later round adds to the RFI number, as the server's `round_label` and NYA's log:
 * round 2 " (reopened)", round 3 " (reopened 2)"; round 1 (and an RFI without rounds) "".
 */
export function roundSuffix(row) {
  const n = roundOf(row);
  if (n === null || n < 2) return "";
  return n === 2 ? " (reopened)" : ` (reopened ${n - 1})`;
}

/**
 * The quiet second line under a round row's number: "Earlier round · 1 of 2" on an earlier
 * round, "Round 2 of 2" on the current one; "" for an RFI without rounds.
 */
export function roundHint(row) {
  const n = roundOf(row);
  if (n === null) return "";
  const of = Number.isInteger(row?.roundCount) && row.roundCount >= n ? ` of ${row.roundCount}` : "";
  return isEarlierRound(row) ? `Earlier round · ${n}${of}` : `Round ${n}${of}`;
}

/**
 * The table row key of round `round` of RFI `rfiId` (backend `rfi_rounds.row_key`): round 1 is
 * the bare RFI id, a later round "<rfi id>~<n>". Used only to open a round's row (detail panel,
 * a link's `round`); never shown. Not an id or a bad round -> null.
 */
export function roundRowKey(rfiId, round) {
  if (typeof rfiId !== "string" || !rfiId || rfiId.includes("~") || !Number.isInteger(round) || round < 1) return null;
  return round === 1 ? rfiId : `${rfiId}~${round}`;
}

// "round" must follow a space: "4487-round2" stays a number
const ROUND_TAIL = /^(.*?)\s+round\s*(\d{1,3})$/i;
// the row's own name, copied from the table: "4487.1 (reopened)" = round 2, "(reopened 2)" = 3
const REOPENED_TAIL = /^(.*?)\s*\(\s*reopened(?:\s+(\d{1,3}))?\s*\)$/i;

/**
 * Typed text with a trailing review round -> {number, round}: "4487.1 round 2" (round 2),
 * "4487.1 (reopened)" (round 2), "4487.1 (reopened 2)" (round 3); anything else -> {number:
 * text (trimmed), round: null}. The number alone is what Find searches.
 */
export function splitRound(text) {
  const s = String(text ?? "").trim();
  const m = ROUND_TAIL.exec(s);
  if (m && m[1].trim() && Number(m[2]) >= 1) return { number: m[1].trim(), round: Number(m[2]) };
  const r = REOPENED_TAIL.exec(s);
  if (r && r[1].trim() && (r[2] === undefined || Number(r[2]) >= 1)) {
    return { number: r[1].trim(), round: r[2] === undefined ? 2 : Number(r[2]) + 1 };
  }
  return { number: s, round: null };
}

/** The kind's legend for the rows shown:RFIs add "Earlier round" only when a row is one. */
export function legendFor(ui, rows) {
  if (!ui?.earlierLegend || !(rows || []).some(isEarlierRound)) return ui?.legend ?? [];
  return [...ui.legend, ui.earlierLegend];
}

// "rev" must follow a space: "033100-REV2" is a number, never number "033100-" + rev 2
const REV_TAIL = /^(.*?)\s+rev(?:ision)?\.?\s*(\d{1,4})$/i;

/**
 * Typed text with a trailing revision ("03 30 00-12 rev 2", "033100-01 Rev2") ->
 * {number, revision}; anything else -> {number: text (trimmed), revision: null}.
 */
export function splitRevision(text) {
  const s = String(text ?? "").trim();
  const m = REV_TAIL.exec(s);
  if (!m || !m[1].trim()) return { number: s, revision: null };
  return { number: m[1].trim(), revision: Number(m[2]) };
}
