// What the submittal detail panel shows, in words: file categories and task statuses (the server
// sends neutral keys or its own words; both read the same here), review rounds newest first,
// files grouped by revision and category, and the details list. Names only, never ids.
import { ApiError } from "./api.js";
import { formatCalendarDate } from "./dates.js";

/**
 * The stored detail of submittal row `id`; with `viewId` (the view the panel is open in) the
 * server judges each `revisionRows[].listed` by that view, as it judges carry-forward and edits.
 */
export const submittalDetailPath = (id, viewId = null) =>
  `/submittals/${encodeURIComponent(id)}${viewId ? `?view=${encodeURIComponent(viewId)}` : ""}`;

// In display order: a revision's files list in this order.
const FILE_CATEGORIES = [
  ["submission", "Submission"],
  ["for_review", "For review"],
  ["review_response", "Review response"],
  ["final_response", "Final response"],
  ["previous_submission", "Previous submission"],
  ["previous_for_review", "Previous for review"],
  ["previous_review_response", "Previous review response"],
  ["previous_final_response", "Previous final response"],
  ["other", "Other files"],
];
const OTHER_FILES = "Other files";
const CATEGORY_WORD = new Map(FILE_CATEGORIES);
const CATEGORY_ORDER = new Map(FILE_CATEGORIES.map(([, word], i) => [word, i]));
const KNOWN_WORDS = new Set(FILE_CATEGORIES.map(([, word]) => word));

/** A file category in words: a neutral key or the server's word; anything else "Other files". */
export function fileCategoryWord(category) {
  const c = String(category ?? "").trim();
  if (CATEGORY_WORD.has(c)) return CATEGORY_WORD.get(c);
  if (KNOWN_WORDS.has(c)) return c;
  return OTHER_FILES;
}

const TASK_WORDS = {
  not_started: "Not started",
  "not started": "Not started",
  in_progress: "In progress",
  "in progress": "In progress",
  completed: "Done",
  done: "Done",
};

/** A review task / step status in words: Not started, In progress, Done, else Other. */
export const taskStatusWord = (status) => TASK_WORDS[String(status ?? "").trim().toLowerCase()] ?? "Other";

const revNumber = (r) => (typeof r?.number === "number" ? r.number : -1);

/** Review rounds, newest first (a round without a number last). */
export function revisionsNewestFirst(revisions) {
  if (!Array.isArray(revisions)) return [];
  return revisions.filter((r) => r && typeof r === "object").slice().sort((a, b) => revNumber(b) - revNumber(a));
}

/**
 * Files grouped for the panel: newest revision first, then by category in display order;
 * `label` = "Submission · rev 1" ("Other files" alone when it has no revision); `thisRow` = the
 * group holds the files of the revision the panel was opened on (the server's `thisRevision`).
 */
export function fileGroups(files) {
  if (!Array.isArray(files)) return [];
  const groups = new Map();
  for (const f of files) {
    if (!f || typeof f !== "object") continue;
    const category = fileCategoryWord(f.category);
    const revision = typeof f.revision === "number" ? f.revision : null;
    const key = `${revision ?? ""}|${category}`;
    if (!groups.has(key)) {
      const label = revision === null ? category : `${category} · rev ${revision}`;
      groups.set(key, { key, category, revision, label, thisRow: false, files: [] });
    }
    const group = groups.get(key);
    group.files.push(f);
    if (f.thisRevision === true) group.thisRow = true;
  }
  return [...groups.values()].sort(
    (a, b) => (b.revision ?? -1) - (a.revision ?? -1) || CATEGORY_ORDER.get(a.category) - CATEGORY_ORDER.get(b.category)
  );
}

const filled = (v) => v !== undefined && v !== null && String(v).trim() !== "";

/**
 * The panel's "Details" list `[{label, value}]` from the full row (`detail.submittal`) and the
 * source's own status word (`detail.statusLabel`); empty values are left out.
 */
export function submittalDetailRows(row, detail) {
  const r = row || {};
  const spec = [r.specSection, r.specTitle].filter(filled).join(" · ");
  const date = (v) => (filled(v) ? formatCalendarDate(v) : "");
  const rows = [
    ["Spec section", spec],
    ["Package", r.package],
    ["Type", r.type],
    ["Priority", r.priority],
    ["Manager", r.manager],
    ["Subcontractor", r.subcontractor],
    ["Submittal due date", date(r.dueDate)],
    ["Required on site", date(r.requiredOnSiteDate)],
    ["Required approval date", date(r.requiredApprovalDate)],
    ["Source status", detail?.statusLabel],
  ];
  return rows.filter(([, v]) => filled(v)).map(([label, value]) => ({ label, value: String(value) }));
}

export const DOWNLOAD_UNAVAILABLE_TEXT =
  "ACC didn't allow the download; the file names are listed so you can open them in ACC.";

/** 409 `{error: "download_unavailable"}`: the source refused the download. */
export const isDownloadUnavailable = (e) =>
  e instanceof ApiError && e.status === 409 && e.body?.error === "download_unavailable";

/**
 * The revision row to copy NYA values from: the highest revision below `focus` that is listed
 * (`detail.revisionRows`: [{id, revision, listed}], `listed` judged by the open view when the
 * detail was read with it), else null. The server picks the same one.
 */
export function previousListedRevision(revisionRows, focus) {
  if (!Array.isArray(revisionRows) || !Number.isInteger(focus)) return null;
  let best = null;
  for (const r of revisionRows) {
    if (!r?.listed || !Number.isInteger(r.revision) || r.revision >= focus || typeof r.id !== "string") continue;
    if (!best || r.revision > best.revision) best = r;
  }
  return best;
}

/** The revision row of `revision` in `detail.revisionRows`, else null. */
export function revisionRowOf(revisionRows, revision) {
  if (!Array.isArray(revisionRows) || !Number.isInteger(revision)) return null;
  return revisionRows.find((r) => r?.revision === revision && typeof r.id === "string") ?? null;
}
