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
    }),
    legend: freeze([
      freeze({ label: "Open", swatch: "border-emerald-300 bg-emerald-50" }),
      freeze({ label: "Revision requested (Open Rev. 1/2)", swatch: "border-amber-300 bg-amber-50" }),
    ]),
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
 * number as today ("" without one). A submittal revision row: the number + "rev" + its
 * revision ("03 30 00-12 rev 2", "No number rev 0"), so two rows of one submittal never read
 * alike; a row without a revision (an older answer) reads as its number. Never the row id.
 */
export function numberLabel(row, ui = KIND_UI[DEFAULT_KIND]) {
  const number = row?.[ui.numberKey];
  if (ui.kind === DEFAULT_KIND) return number || "";
  const rev = row?.revision;
  if (!Number.isInteger(rev) || rev < 0) return number || "";
  return `${number || ui.noNumber} rev ${rev}`;
}

/** An earlier revision row (the server's `isCurrentRevision: false`); never an RFI. */
export const isSuperseded = (row) => row?.isCurrentRevision === false;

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
