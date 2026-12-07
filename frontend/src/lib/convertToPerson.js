// "Convert to Person column…" (people-directory Task 5b): which Text columns go together, and
// every word the dialog shows. The server (`backend/person_convert.py`) is the authority: it
// refuses an incomplete set, re-checks everything under its locks and answers names only.
import { fold } from "./internalColumnsPanel.js";

export const WHOLE_PROJECT = "Whole project";
export const RESULT_WORDS = {
  unmatched: "Matches nobody",
  ambiguous: "Matches more than one person",
  conflicting: "Different teams in different views",
  too_many: "More than 8 people",
};
export const PART_WORDS = {
  unmatched: "matches nobody",
  ambiguous: "matches more than one person",
  too_many: "too many people",
};
export const NOT_CONVERTED_HELP =
  "These RFIs get no Person value. Their text stays in the archived Text columns (Project setup, Archived NYA columns), and the INC 3 log keeps showing it with a note until you assign a team.";
export const STALE_PREVIEW = "Someone changed a value since this preview. It has been run again; check it and convert.";
export const LEFT_OUT_HELP = "Rename it in that view first, or archive it, then preview again.";

const where = (viewName) => viewName || WHOLE_PROJECT;

/** "A", "A and B", "A, B and C". */
export function listJoin(items) {
  const list = (items || []).filter(Boolean);
  if (list.length <= 1) return list.join("");
  return `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
}

const plural = (n, one, many) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/**
 * Every live Text column of the field source whose folded name equals `column`'s (the column
 * itself included), project scope first then by view name: the set a conversion must take.
 * `views` (id -> name) names each one.
 */
export function sameNameTextColumns(internal, column, views = []) {
  const name = fold(column?.name);
  const viewName = new Map((views || []).map((v) => [v.id, v.name]));
  return (internal || [])
    .filter((c) => c && !c.archivedAt && c.type === "text" && fold(c.name) === name)
    .map((c) => ({ ...c, viewName: c.scope === "view" ? viewName.get(c.viewId) ?? null : null }))
    .sort((a, b) => (a.scope === "project" ? -1 : b.scope === "project" ? 1 : String(a.viewName ?? "").localeCompare(String(b.viewName ?? ""))));
}

export const dialogTitle = (name) => `Convert “${name}” to a Person column`;

/** "Engr in INC 2, INC 3 and INC 4 become one project-wide column. Each RFI keeps one team, shared by every view." */
export function sourcesSentence(name, sources) {
  const places = (sources || []).map((s) => where(s.viewName));
  const subject = places.length > 1 ? `${name} in ${listJoin(places)} become` : `${name} (${places[0] ?? WHOLE_PROJECT}) becomes`;
  return `${subject} one project-wide Person column. Each RFI keeps one team, shared by every view.`;
}

/**
 * The preview as sentences: "212 RFIs match a team." "14 values match nobody: JB (9), MK (5)."
 * "3 RFIs hold different teams in INC 2 and INC 3." ...
 */
export function previewSentences(preview) {
  const c = preview?.counts || {};
  const out = [];
  if (c.matched) {
    out.push(`${plural(c.matched, "RFI matches a team", "RFIs match a team")}.`);
    if (c.matchedInactive) {
      out.push(`${plural(c.matchedInactive, "of them includes", "of them include")} someone marked inactive or who left NYA; they are assigned anyway and marked.`);
    }
  } else {
    out.push("No RFI matches a team yet.");
  }
  const unmatched = preview?.unmatchedTexts || [];
  if (unmatched.length) {
    const total = unmatched.reduce((n, u) => n + (u.count || 0), 0);
    const shown = unmatched.slice(0, 6).map((u) => `${u.text} (${u.count})`);
    const more = unmatched.length > 6 ? ` and ${unmatched.length - 6} more` : "";
    out.push(`${plural(total, "value matches", "values match")} nobody: ${shown.join(", ")}${more}.`);
  }
  if (c.conflicting) {
    const places = listJoin((preview?.sources || []).map((s) => where(s.viewName)));
    out.push(`${plural(c.conflicting, "RFI holds", "RFIs hold")} different teams in ${places}.`);
  }
  if (c.ambiguous) out.push(`${plural(c.ambiguous, "RFI matches", "RFIs match")} more than one person.`);
  if (c.tooMany) out.push(`${plural(c.tooMany, "RFI names", "RFIs name")} more than 8 people.`);
  return out;
}

/** RFIs that get no value (everything but matched and blank). */
export const notConvertedCount = (counts) =>
  (counts?.unmatched || 0) + (counts?.ambiguous || 0) + (counts?.conflicting || 0) + (counts?.tooMany || 0);

/** The Convert button's sentence: what it creates, writes and keeps. */
export function convertSentence(name, counts) {
  const kept = notConvertedCount(counts);
  const parts = [`Creates the Person column “${name}”, writes ${plural(counts?.matched || 0, "value", "values")}`];
  if (kept) {
    return `${parts[0]}, keeps the ${plural(kept, "other", "others")} in the archived Text columns. Until you assign their team, the INC 3 log shows their old text with a note.`;
  }
  return `${parts[0]}. The Text columns are archived; their values are kept.`;
}

export function doneSentence(name, counts) {
  const kept = notConvertedCount(counts);
  return `“${name}” is now a Person column with ${plural(counts?.matched || 0, "team", "teams")}.${
    kept ? ` ${plural(kept, "RFI needs", "RFIs need")} a team set by hand:` : ""
  }`;
}

/** A part of a cell that could be NYA staff initials ("Find in the NYA list…"). */
export const looksLikeInitials = (u) => (typeof u?.looksLikeInitials === "boolean" ? u.looksLikeInitials : /^[A-Za-z]{1,4}$/.test(String(u?.text ?? "")));

/** A refused preview / convert, in words (never a code or an id). */
export function convertErrorText(err) {
  const body = err?.body || {};
  switch (body.error) {
    case "no_people":
      return "Add the project's people first (Project setup, People), then convert.";
    case "not_text_column":
      return `${body.column?.name ?? "That column"} isn't a Text column, or it was archived. Only Text columns can be converted.`;
    case "names_differ":
      return "These columns don't share one name. Only same-name columns are converted together.";
    case "same_name_column_left_out": {
      const cols = (body.columns || []).map((c) => `${c.name} in ${where(c.viewName)}${c.type && c.type !== "text" ? ` (${c.type})` : ""}`);
      return cols.length
        ? `${listJoin(cols)} ${cols.length === 1 ? "is" : "are"} not part of this conversion. ${LEFT_OUT_HELP}`
        : `Another column with this name exists. ${LEFT_OUT_HELP}`;
    }
    case "stale_internal_column":
      return `${body.column?.name ?? "A column"} in ${where(body.viewName)} changed since you opened this. Close and open it again.`;
    case "stale_preview":
      return STALE_PREVIEW;
    case "too_many_values":
      return "Too many values to convert at once (over 20,000). Nothing was changed.";
    default:
      if (err?.status === 403) return "Converting needs project settings rights and the right to manage people.";
      if (err?.status === 404) return "One of these columns is no longer available. Close and open the panel again.";
      return "Couldn't convert — please try again. Nothing was changed.";
  }
}

/** Adding a person from the dialog, refused: in words. */
export function addPersonErrorText(err) {
  const body = err?.body || {};
  if (body.error === "initials_taken") return `${body.holder ? `${body.holder} already uses` : "Someone already uses"} these initials on this project.`;
  if (body.error === "person_exists") return "Someone with this name is already on the project.";
  if (body.error === "person_inactive") return "This person is on the project but marked inactive. Make them active again in Project setup, People.";
  if (err?.status === 403) return "Adding people needs the right to manage people.";
  return "Couldn't add the person — please try again.";
}
