// The document kinds a project can show (RFIs always, Submittals when turned on): the words,
// number key, export file prefix, URL parameter and table bits of each. Every noun a shared
// screen shows comes from here (through `useItemKind()`), never a hard-coded "RFI".
// A leaf module (no imports), so any lib file can read it without an import cycle.

const freeze = (o) => Object.freeze(o);

export const RFI = "rfi";
export const SUBMITTAL = "submittal";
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
    // RFI), reviewed = back from review, waiting on the manager (as a revision requested)
    statusTint: freeze({
      in_review: freeze({ background: "#ecfdf5" }),
      reviewed: freeze({ background: "#fffbeb" }),
    }),
    legend: freeze([
      freeze({ label: "In review", swatch: "border-emerald-300 bg-emerald-50" }),
      freeze({ label: "Reviewed, waiting on the manager", swatch: "border-amber-300 bg-amber-50" }),
    ]),
    downloadKey: "attachmentsCount",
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
