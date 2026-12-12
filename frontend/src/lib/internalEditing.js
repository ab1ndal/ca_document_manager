// Inline editing of NYA cells: the words and the pure pieces the table, the hook and the page share.
import { personRefusal } from "./personPicker.js";
import { displayInternal, sameInternalValue } from "@/lib/internalColumns";
import { DEFAULT_KIND, kindUi, numberLabel } from "@/lib/itemKinds";
import { finishedLine, refusedToast } from "@/lib/cellLocks";

/** The table's help (its ⓘ) while NYA cells are editable, in the kind's words: the click model. */
export const editHelp = (kind = DEFAULT_KIND) =>
  `One click on an NYA cell (tinted, with a pencil) edits it (typing or Enter does too); Tab saves and moves on. Double-click a row (or press Enter on another cell) to open the full ${kindUi(kind).countOne}. A shortened note opens with a click, Enter or F2 (typing doesn't edit it).`;
/** The table's help (its ⓘ) when nothing in it is editable. */
export const readHelp = (kind = DEFAULT_KIND) => `Double-click a row (or press Enter) to open the full ${kindUi(kind).countOne}. Tab moves to the next cell.`;
export const EDIT_HELP = editHelp();
export const HEADER_TIP_EDIT =
  "Your team's column. Click a cell (or type, or press Enter) to edit it; Tab saves and moves on. A shortened note opens with a click, Enter or F2.";
export const HEADER_TIP_READ = "Your team's column (view only)";
export const NOT_SAVED = "Not saved";
export const CONFLICT_MARK = "Your change wasn't saved";
export const cutMark = (kind = DEFAULT_KIND) => `Shortened here; open the ${kindUi(kind).countOne} to read the full text.`;
export const CUT_MARK = cutMark();
// a shortened note the user may edit: typing doesn't start the editor (the whole text is read first)
export const CUT_MARK_EDIT = "Shortened here; click (or press Enter or F2) to edit the full text. Typing doesn't edit it.";

export const BACK_PILL = "Back with NYA";
/** Tooltip of the "Back with NYA" pill on the RFI number cell. */
export const backTip = (date) =>
  `Returned to NYA${date ? ` on ${date}` : ""} after NYA's response; NYA columns may still describe the earlier round`;
/** Tooltip of an "Earlier round" mark on an NYA cell. */
export const earlierTip = (date, kind = DEFAULT_KIND) =>
  `Set before this ${kindUi(kind).countOne} came back to NYA${date ? ` on ${date}` : ""}`;
/** The detail panel's line for a row back with NYA. */
export const backSentence = (date) =>
  `Back with NYA${date ? ` since ${date}` : ""}: values marked Earlier round were set before.`;
/** The toolbar filter: "Back with NYA (3)". */
export const backFilterText = (n) => `${BACK_PILL} (${n})`;
export const fullFailed = (kind = DEFAULT_KIND) =>
  `Couldn't load the full text, so the note can't be edited here. Open the ${kindUi(kind).countOne} to try again.`;
export const FULL_FAILED = fullFailed();

/** The leave prompt's sentence: what switching does to the unsaved NYA changes. */
export const leaveText = (n, target) =>
  `${n === 1 ? "A change" : `${n} changes`} to NYA columns ${n === 1 ? "wasn't" : "weren't"} saved. ` +
  `Switching to ${target || "another list"} discards ${n === 1 ? "it" : "them"}.`;

/** "1 change not saved" / "2 changes not saved". */
export const unsavedText = (n) => `${n} ${n === 1 ? "change" : "changes"} not saved`;

/** The bulk discard's confirm title: names how many changes are lost. */
export const discardTitle = (n) => `Discard ${n} NYA ${n === 1 ? "change" : "changes"}?`;

/**
 * Edits Retry re-sends: failed saves and held ones (refused or taken over while someone else
 * was editing the cell; the typed text is kept).
 */
export const isRetryable = (status) => status === "failed" || status === "held";

/** Edits that still need the user: failed, held or conflict (saving ones settle on their own). */
export const openProblems = (edits) =>
  Object.values(edits || {}).filter((e) => isRetryable(e.status) || e.status === "conflict");

/** The leave prompt for these open problems: {count, failed (Retry applies), target, problems}. */
export const leavePending = (problems, target) => ({
  count: problems.length,
  failed: problems.some((e) => isRetryable(e.status)),
  target,
  problems,
});

const tick = () => new Promise((r) => setTimeout(r, 0));
/**
 * Before leaving the table (switch, export): commit the open editor, wait for every NYA save in
 * flight, then read the edits again -> the failed / conflicting ones (a save that fails while
 * waiting counts; nothing is lost by moving on).
 */
export async function settledProblems(commit, waitForSaves, readEdits) {
  commit?.();
  await tick(); // the committed value reaches its save
  await waitForSaves?.();
  await tick(); // the settled state reaches readEdits
  return openProblems(readEdits());
}

/**
 * The table's rows with pending edits shown: only rows with an edit get a new object
 * ({...row, [key]: mine, _editState: {[key]: status}}); every other row keeps its identity.
 */
export function rowsWithEdits(rows, edits) {
  const list = Object.values(edits || {});
  if (!list.length || !Array.isArray(rows)) return rows;
  const byRow = new Map();
  for (const e of list) {
    if (!byRow.has(e.rfiId)) byRow.set(e.rfiId, []);
    byRow.get(e.rfiId).push(e);
  }
  return rows.map((r) => {
    const mine = byRow.get(r.id);
    if (!mine) return r;
    const next = { ...r, _editState: { ...(r._editState || {}) } };
    for (const e of mine) {
      if (e.value === null || e.value === undefined) delete next[e.key];
      else next[e.key] = e.value;
      next._editState[e.key] = e.status;
    }
    return next;
  });
}

/** The time of a change in the user's words ("2:14 PM" today, else "03/14/2026"). */
export function changeTime(iso, now = new Date()) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toDateString() === now.toDateString()
    ? d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })
    : d.toLocaleDateString("en-US", { month: "2-digit", day: "2-digit", year: "numeric" });
}

const ident = (row, kind) => {
  const ui = kindUi(kind);
  const label = numberLabel(row, ui);
  return label ? `${ui.noun} ${label}` : `this ${ui.countOne}`;
};

/**
 * What a failed save means, by the server's error code (never by error class):
 * {kind: "conflict" | "archived" | "not_in_view" | "locked" | "invalid" | "failed", toast}.
 * "locked" (423): someone else is editing the cell; the toast names them.
 */
export function classifySaveError(err, column, row, kind = DEFAULT_KIND) {
  const code = err?.body?.error;
  const name = column?.name || "this column";
  if (code === "locked" || err?.status === 423) return { kind: "locked", toast: refusedToast(err?.body?.name) };
  if (code === "conflict") {
    const who = err.body.updatedBy || "Someone";
    const at = changeTime(err.body.updatedAt);
    return { kind: "conflict", toast: `${who} changed ${name}${at ? ` at ${at}` : ""}. Your text is kept: Review.` };
  }
  if (code === "column_archived") return { kind: "archived", toast: `This column was archived; your value for ${ident(row, kind)} is kept.` };
  if (code === "not_in_view") return { kind: "not_in_view", toast: `This ${kindUi(kind).countOne} is no longer in this view.` };
  // a Person save naming someone marked inactive / gone meanwhile: say who; the caller reloads people
  const refused = personRefusal(err);
  if (refused) return { kind: "person", toast: refused };
  if (code === "unknown_file") {
    return { kind: "invalid", toast: `Couldn't save ${name} for ${ident(row, kind)}: a file is not one of its files in ACC. Open the list again and pick from it.` };
  }
  if (err?.status === 400) {
    return { kind: "invalid", toast: `Couldn't save ${name} for ${ident(row, kind)}: ${err.body?.message || "the value isn't accepted"}.` };
  }
  return { kind: "failed", toast: `Couldn't save ${name} for ${ident(row, kind)}.` };
}

/** The server's current value already equals mine (a retry after a commit that looked failed). */
export const alreadySaved = (current, mine) => !!current && sameInternalValue(current.value, mine);

/** A cell's text for a stored value (blank -> "—"); `people` = the view's Person labels. */
export const cellText = (column, value, people = undefined) => displayInternal(column, value, people) ?? "—";

/** A teammate's value marks its cell this long, then the mark fades over FLASH_FADE_MS. */
export const FLASH_MS = 1500;
export const FLASH_FADE_MS = 400;
/**
 * The updated mark of a cell whose value arrived at `at` (ms): "on", "fade" or null. Read from the
 * arrival time at render, so a re-created cell never restarts it.
 */
export function flashPhase(at, now = Date.now()) {
  if (!Number.isFinite(at)) return null;
  const age = now - at;
  if (age < FLASH_MS) return "on";
  if (age < FLASH_MS + FLASH_FADE_MS) return "fade";
  return null;
}

/**
 * The line of a held edit (typed text kept after someone else's reservation refused or took
 * the cell): {text, review}. Once the holder is gone it names them ("Maria Lopez finished. Retry
 * or Review"); taken over: "Your change wasn't saved"; else "Not saved". `review` = offer Review.
 */
export function heldLine(edit, lockedNow) {
  if (!lockedNow && edit?.by && (edit.reason === "locked" || edit.reason === "taken_over")) {
    return { text: finishedLine(edit.by), review: true };
  }
  if (edit?.reason === "taken_over") return { text: CONFLICT_MARK, review: true };
  return { text: NOT_SAVED, review: false };
}
