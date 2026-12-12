// Table columns -> NYA columns: who may add or change them, and every word the panel, its
// dialogs and Save as show about them. Rights mirror the server (`app_internal.py`): a
// view-scope column needs a shared view the user can edit; a project-scope one needs project
// settings rights; listing either on the view needs the right to save the view's columns.
import { fieldLabel } from "./fieldCatalog.js";
import { LIMITS, columnsForView } from "./internalColumns.js";

export const fold = (s) => String(s ?? "").split(/\s+/).filter(Boolean).join(" ").toLowerCase();

export const PM_ONLY = "A PM can add NYA columns to this view.";
export const PRIVATE_ONLY_TEXT = "Only shared views can have their own NYA columns. Save a shared view to add some.";
export const NOT_SHARED_REASON = "Only shared views can have their own NYA columns";
export const NO_SETTINGS_REASON = "Needs project settings rights";
export const NO_EDIT_REASON = "Needs the right to edit this view";
export const SCOPE_FIXED = "Scope can't be changed later; the type can't either, except Text to Notes.";
/** The edit dialog's one type change (Text columns only). */
export const TO_NOTES = "Change to Notes";
export const TO_NOTES_HINT =
  "Allows longer, multi-line text. The table shows the first 200 characters; the detail panel and export show all of it.";
/** Why "Change to Notes" is off: a Notes column can't be filled automatically. */
export const TO_NOTES_RULE_HINT = "Turn off Fill automatically first: a Notes column can't be filled automatically.";
export const PROJECT_HELP = "One value per RFI, shared by every view that shows it (e.g. Engr).";
export const PERSON_COMING = "Need to assign people? Use the Person type; a Text column's values can be converted to it.";
/** Why a Person column is always project-wide (shown on the locked "This view" choice). */
export const PERSON_SCOPE = "A Person column belongs to the whole project, so every view shows the same team.";
export const NONE_OPTION = "— None —";
export const STALE_TEXT = "This view changed since you opened the panel. Reload it to add the column.";
export const COPY_HELP = "Copies the column and its options, not the values.";
export const ARCHIVED_HINT = "Archived, or no longer part of this view. The values are kept; a PM or Admin can restore the column in Project setup.";
export const NOT_LOADED_HINT = "NYA columns couldn't be loaded. These stay on the view; reopen the panel to try again.";
export const COLUMN_CHANGED = "Someone changed this column since you opened it. Check it and try again.";

export const scopeHelp = (viewName) => `Values belong to ${viewName} only; other views keep their own.`;

const ok = { allowed: true, reason: null };
const no = (reason) => ({ allowed: false, reason });

/**
 * {view, project, any, line}: may the user add a column of each scope to `view` (shown with the
 * reason when not), any scope at all, and the quiet line shown instead of the actions.
 */
export function nyaRights({ view, canSettings }) {
  const editable = view?.canEdit === true;
  const isShared = view?.visibility === "shared";
  const viewScope = !isShared ? no(NOT_SHARED_REASON) : editable ? ok : no(NO_EDIT_REASON);
  const projectScope = !canSettings ? no(NO_SETTINGS_REASON) : editable ? ok : no(NO_EDIT_REASON);
  const any = viewScope.allowed || projectScope.allowed;
  return { view: viewScope, project: projectScope, any, line: any ? null : isShared ? PM_ONLY : PRIVATE_ONLY_TEXT };
}

/** Rename / options / archive: view scope by the view's edit right, project scope by settings rights. */
export function canManageColumn(column, { view, canSettings }) {
  if (column?.scope === "project") return !!canSettings;
  return view?.visibility === "shared" && view?.canEdit === true && column?.viewId === view?.id;
}

export function nameError(name) {
  const n = String(name ?? "").trim();
  if (!n) return "Give the column a name.";
  if (n.length > LIMITS.name) return `Keep the name to ${LIMITS.name} characters or fewer.`;
  return null;
}

/** A warning (never an error) when an ACC field has the same name. */
export function accNameWarning(name, source) {
  const n = fold(name);
  if (!n) return null;
  const field = (source?.catalog?.fields || []).find((f) => !f.hidden && fold(fieldLabel(f)) === n);
  return field ? `An ACC field is also named ${fieldLabel(field)}. Both can be shown; this one is marked NYA.` : null;
}

const CODES = {
  stale_view: STALE_TEXT,
  too_many_columns: "This project has 200 NYA columns, the most it can have. Archive one first.",
  view_not_shared: `${NOT_SHARED_REASON}.`,
  invalid_name: `Give the column a name of up to ${LIMITS.name} characters.`,
  invalid_options: "Each option needs a name of up to 80 characters, all different.",
  too_many_options: "A column can have up to 100 options.",
  type_not_available: "This type isn't available yet.",
  invalid_type: "Pick a type.",
  type_change_not_allowed: "Only a Text column can change type, and only to Notes.",
  invalid_scope: "Pick where the values belong.",
  stale_internal_column: COLUMN_CHANGED,
  view_missing: "The view this column belonged to is gone, so it can't be restored.",
  column_archived: "This column was archived meanwhile.",
};

/** A refused create / copy / preset / edit in words; the clash is named. */
export function columnErrorText(err, { scope, viewName } = {}) {
  const code = err?.body?.error;
  if (code === "duplicate_name") {
    const name = err.body.name || "that name";
    return scope === "view" && viewName
      ? `${viewName} already has a column named ${name}.`
      : `This project already has a column named ${name}.`;
  }
  if (code && CODES[code]) return CODES[code];
  if (err?.status === 403) return "You don't have the rights to change this view's NYA columns.";
  if (err?.status === 404) return "This view or column is no longer available. Close the panel and open it again.";
  return "Couldn't save the NYA column — please try again.";
}

export const archiveText = () =>
  "It disappears from every view. Its values are kept, and a PM or Admin can restore it from Project setup.";

/** The names of the views listing a project-scope column (sorted); [] for a view-scope one. */
export function showsIn(column, views) {
  if (column?.scope !== "project") return [];
  const names = new Set();
  for (const v of Array.isArray(views) ? views : []) {
    if ((v?.columns || []).some((c) => c?.key === column.key)) names.add(v.name);
  }
  return [...names].sort((a, b) => a.localeCompare(b));
}

export const viewHasColumnsText = (names) =>
  `Archive this view's NYA columns first: ${(names || []).join(", ")}.`;

/** The project's NYA columns with `columns` (returned by a write) put in (by id). */
export function upsertInternal(source, columns) {
  const list = Array.isArray(source?.internal) ? [...source.internal] : [];
  for (const c of columns || []) {
    if (!c?.id) continue;
    const i = list.findIndex((x) => x.id === c.id);
    if (i === -1) list.push(c);
    else list[i] = c;
  }
  return { ...(source || { catalog: null }), internal: list };
}

// ------------------------------------------------------------------ options

let uidSeq = 0;
export const newOptionUid = () => `new-${++uidSeq}`;

/** The options editor's rows: stored options keep their id (never removed, only retired). */
export function optionsDraft(column) {
  return (column?.options || []).map((o) => ({ uid: o.id, id: o.id, label: o.label, retired: !!o.retired, stored: true }));
}

/** The rows as the server takes them: stored ones with their id, new ones without. */
export function optionsPayload(rows) {
  return (rows || []).map((o) =>
    o.stored ? { id: o.id, label: String(o.label ?? "").trim(), retired: !!o.retired } : { label: String(o.label ?? "").trim(), retired: false }
  );
}

export function optionsError(rows) {
  const list = rows || [];
  if (!list.length) return "Add at least one option.";
  if (list.length > LIMITS.options) return `A column can have up to ${LIMITS.options} options.`;
  const seen = new Set();
  for (const o of list) {
    const label = String(o.label ?? "").trim();
    if (!label) return "Give every option a name.";
    if (label.length > LIMITS.option) return `Keep option names to ${LIMITS.option} characters or fewer.`;
    if (seen.has(fold(label))) return "Each option needs a different name.";
    seen.add(fold(label));
  }
  return null;
}

// ------------------------------------------------------------------ copy and log layouts

/**
 * "Add from another view": the other views the user sees that own live NYA columns, each with
 * its columns; a name already used on `viewId` (its own or a project-wide one) is `taken`.
 */
export function copySources(views, internal, viewId) {
  const here = new Set(columnsForView(internal, viewId).map((c) => fold(c.name)));
  const out = [];
  for (const view of Array.isArray(views) ? views : []) {
    if (!view || view.id === viewId) continue;
    const own = (internal || []).filter((c) => !c.archivedAt && c.scope === "view" && c.viewId === view.id);
    if (own.length) out.push({ view, columns: own.map((column) => ({ column, taken: here.has(fold(column.name)) })) });
  }
  return out;
}

export function copyNote(skipped) {
  if (!skipped?.length) return "";
  return `Not copied: ${skipped.join(", ")} (this view already has ${skipped.length === 1 ? "one" : "them"}).`;
}

export function presetResultText(created, skipped) {
  const parts = [];
  if (created?.length) parts.push(`Added ${created.map((c) => c.name).join(", ")}.`);
  if (skipped?.length) parts.push(`Already on this view: ${skipped.join(", ")}.`);
  return parts.join(" ");
}

export const layoutActionText = (layout) => `Add the ${layout.name}'s columns`;
export const layoutHelpText = (layout) =>
  `Creates the columns this log uses, with its exact names, so Export for ${layout.name} fills them. You can rename or change options later.`;
export const layoutGoneText = (layout) => `This project no longer uses the ${layout.name} format.`;

// ------------------------------------------------------------------ Save as

/**
 * The Save as checkbox "Copy this view's NYA columns (empty)": shown when the source view owns
 * live NYA columns and the user may edit NYA values; disabled (with the reason) for a private copy.
 */
export function copyCheckboxState({ source, internal, canInternal, visibility }) {
  const owns = (internal || []).some((c) => !c.archivedAt && c.scope === "view" && c.viewId === source?.id);
  if (!owns || !canInternal) return { shown: false, disabled: true, reason: null };
  if (visibility !== "shared") return { shown: true, disabled: true, reason: NOT_SHARED_REASON };
  return { shown: true, disabled: false, reason: null };
}

/** The toasts after Save as: saved, then the copied or the dropped NYA columns by name. */
export function savedAsToast(created, sourceName) {
  const out = [{ text: `${created?.name || "The view"} saved.`, kind: "info" }];
  const copied = created?.copiedInternalColumns;
  const dropped = created?.droppedInternalColumns;
  if (copied?.length) out.push({ text: `Copied NYA columns (empty): ${copied.join(", ")}`, kind: "info" });
  if (dropped?.length) {
    out.push({ text: `NYA columns of ${sourceName} stay with ${sourceName}: ${dropped.join(", ")}`, kind: "warning" });
  }
  return out;
}

// ---------------------------------------------------------------- carry-forward (submittals, RFI rounds)
// "Copy empty NYA fields from rev N" / "... from round N": a submittal revision row (or a later
// review round row of a reopened RFI) takes the previous listed revision's (round's) NYA values into its empty cells (never over a value, never into a cell someone is
// editing). The server answers numbers; the words are here, zero clauses dropped.

/** The panel button: names its source revision (or, for an RFI round row, `{round}`). */
export const carryButtonText = (from) =>
  from && typeof from === "object" && Number.isInteger(from.round)
    ? `Copy empty NYA fields from round ${from.round}`
    : `Copy empty NYA fields from rev ${from}`;
export const CARRY_HELP = "Fills only the empty NYA fields of this row; values already set are kept.";

const values = (n) => `${n} NYA ${n === 1 ? "value" : "values"}`;
const clauses = (parts) => parts.filter(([n]) => Number(n) > 0).map(([n, word]) => `${n} ${word}`).join(", ");

/**
 * The toast after a copy: "Copied 2 NYA values from rev 1 (1 already filled)"; nothing copied:
 * "Nothing copied from rev 1 (3 already filled)"; nothing to copy: "rev 1 has no NYA values to copy".
 */
export function carriedText({ copied = [], skippedFilled = 0, skippedLocked = 0, skippedInvalid = 0, fromRevision, fromRound } = {}) {
  const n = Array.isArray(copied) ? copied.length : 0;
  const why = clauses([
    [skippedFilled, "already filled"],
    [skippedLocked, "being edited by someone"],
    [skippedInvalid, "no longer fit the column"],
  ]);
  // an RFI review round row copies from an earlier round ("round 1"), a submittal from a rev
  const from = Number.isInteger(fromRound) ? `round ${fromRound}` : `rev ${fromRevision}`;
  if (n > 0) return `Copied ${values(n)} from ${from}${why ? ` (${why})` : ""}.`;
  if (why) return `Nothing copied from ${from} (${why}).`;
  return `${from[0].toUpperCase()}${from.slice(1)} has no NYA values to copy.`;
}

/** The toast after Undo: "Copy undone: 2 NYA values cleared (1 changed since, kept)." */
export function carryUndoneText({ cleared = [], skippedChanged = 0, skippedLocked = 0 } = {}) {
  const n = Array.isArray(cleared) ? cleared.length : 0;
  const why = clauses([
    [skippedChanged, "changed since, kept"],
    [skippedLocked, "being edited, kept"],
  ]);
  if (n > 0) return `Copy undone: ${values(n)} cleared${why ? ` (${why})` : ""}.`;
  return `Nothing cleared${why ? ` (${why})` : ""}.`;
}

/** A failed copy or undo in words, by the server's code (never shown). */
export function carryErrorText(err, { undo = false, round = false } = {}) {
  const code = err?.body?.error;
  if (code === "no_previous_revision") return "No earlier revision of this submittal is listed in this view, so there is nothing to copy.";
  if (code === "no_previous_round") return "No earlier review round of this RFI is listed in this view, so there is nothing to copy.";
  if (code === "not_in_view") return round ? "This review round of the RFI is no longer in this view." : "This submittal revision is no longer in this view.";
  if (err?.status === 403) return "You can't change NYA fields on this project.";
  return undo ? "Couldn't undo the copy. Try again." : "Couldn't copy the NYA fields. Try again.";
}
