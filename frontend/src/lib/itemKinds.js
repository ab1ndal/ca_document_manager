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
    urlParam: "rfi",
    noNumber: "No number",
    // today's REQUIRED_COLUMN_KEYS (lib/columnsPanel.js); pinned equal by itemKinds.test.js
    requiredColumns: freeze(["customIdentifier", "title", "question", "receivedByNyaAt", "respondedByNyaAt", "dueDate"]),
    // row tints by status (lower-cased), as RFITable's ROW_TINT; legend swatches use the same colours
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
    urlParam: "submittal",
    noNumber: "No number",
    requiredColumns: freeze(["number", "title"]),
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
