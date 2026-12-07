// The team picker of a Person NYA column (people-directory Task 9): words, the options it lists
// and the team edits (add / remove / make lead), all pure. The picker lists the project's people
// only (staff on this project, outside people, companies); never the NYA list.
import { MAX_TEAM, assignable, isInactive, peopleMap, personEntry, pickerOptions, teamIds } from "./people.js";

export const PICKER_HINT = "Enter adds or removes · Tab reaches the team and buttons · Ctrl+Enter saves · Esc cancels";
export const PANEL_HINT = "Enter adds or removes · Ctrl+Enter saves · Esc cancels";
export const TEAM_FULL = `A team holds up to ${MAX_TEAM} people`;
export const SHOW_INACTIVE = "Show inactive / former";
export const INACTIVE_GROUP = "Inactive & former - assigning is recorded";
export const NO_TEAM = "No one assigned yet";
export const LOADING_PEOPLE = "Loading the project's people…";
export const PEOPLE_FAILED = "The project's people couldn't be loaded.";
export const NO_PEOPLE = "No one is on this project's people list yet.";
export const ADD_ON_SETUP = "Add people on Project setup";
export const RELOAD_PEOPLE = "Reload people";
export const LEAD = "Lead";

/** "No one matches “jb”." / the empty list's words. */
export const noMatch = (query) => (String(query || "").trim() ? `No one matches “${String(query).trim()}”.` : NO_PEOPLE);

/** The footnote for PMs / Admins: invited members can't be assigned until they have a name. */
export function unnamedFootnote(n) {
  if (!n) return "";
  return n === 1
    ? "1 invited member needs a name before they can be assigned - Project setup"
    : `${n} invited members need a name before they can be assigned - Project setup`;
}

/** How many people of the list can't be assigned because they have no name (invited members). */
export const unnamedCount = (people) => (people || []).filter((p) => assignable(p, { allowInactive: true }) === "person_unnamed").length;

/** An option's quiet status words ("" when active). */
export function statusTag(status) {
  if (status === "firm_inactive") return "Inactive at NYA";
  if (status === "former") return "Left NYA";
  if (status === "inactive") return "Inactive";
  return "";
}

/** An option's quiet second line: the company, else the kind. */
export function kindWords(p) {
  if (p?.kind === "company") return "Company";
  if (p?.kind === "staff") return "NYA";
  const company = String(p?.company ?? "").trim();
  return company || "Outside";
}

/**
 * The listbox items: [{key, person, group, unavailable}] in picker order (active first; with
 * `showInactive` the inactive / left people after them under INACTIVE_GROUP). A person not on
 * the team is unavailable once the team is full.
 */
export function pickerItems(people, { query = "", showInactive = false, team = [] } = {}) {
  const full = team.length >= MAX_TEAM;
  return pickerOptions(people, { showInactive, query }).map((p) => ({
    key: p.id,
    person: p,
    group: isInactive(p.status) ? INACTIVE_GROUP : null,
    unavailable: full && !team.includes(p.id),
  }));
}

/** The team with `id` added at the end or, when on it, removed: {team, change: "added" | "removed" | "full"}. */
export function toggleMember(team, id) {
  if (team.includes(id)) return { team: team.filter((x) => x !== id), change: "removed" };
  if (team.length >= MAX_TEAM) return { team, change: "full" };
  return { team: [...team, id], change: "added" };
}

/** `id` moved to the front (the lead). */
export const makeLead = (team, id) => (team.includes(id) ? [id, ...team.filter((x) => x !== id)] : team);

/** The same people in the same order (the lead counts). */
export const sameTeam = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);

/** The stored value of a team: the id list, or null when empty (a clear). */
export const teamValue = (team) => (team.length ? [...team] : null);

/**
 * Whether the save must say `allowInactive`: someone added (not on `original`) is inactive or
 * left NYA (only a PM / Admin can pick them; the server records it).
 */
export function needsAllowInactive(original, team, people) {
  const before = new Set(teamIds(original));
  const byId = new Map((people || []).map((p) => [p.id, p]));
  return team.some((id) => !before.has(id) && isInactive(byId.get(id)?.status));
}

/** Labels for the team chips: the directory's, then the view's map (a later entry wins). */
export function chipLabels(people, labels) {
  return { ...peopleMap(people || []), ...(labels || {}) };
}

/** One chip's words: {label, name, initials, status}; never an id. */
export function chipOf(id, map) {
  const e = personEntry(id, map);
  const name = e.label.replace(/\s*\([^)]*\)$/, "") || e.label;
  return { label: e.label, name, initials: String(e.initials || "").trim(), status: e.status };
}

/** The screen-reader text of a team cell: "Team: Eleanor Siow (lead), Ana Zhou, Jay Bell (inactive)". */
export function teamSrText(ids, map) {
  if (!ids.length) return "";
  const parts = ids.map((id, i) => {
    const c = chipOf(id, map);
    const marker = markerOf(c.status);
    return `${c.name}${i === 0 && ids.length > 1 ? " (lead)" : ""}${marker ? ` ${marker}` : ""}`;
  });
  return `Team: ${parts.join(", ")}`;
}

/** The cell / picker marker: "(inactive)" (on the project or at NYA), "(left NYA)", else "". */
export function markerOf(status) {
  if (status === "former") return "(left NYA)";
  if (status === "inactive" || status === "firm_inactive") return "(inactive)";
  return "";
}

/** Announcements of the picker's polite live region. */
export const said = {
  added: (name) => `${name} added`,
  removed: (name) => `${name} removed`,
  lead: (name) => `${name} is now the lead`,
  full: () => TEAM_FULL,
};

/** A save refusal about a person (403 person_inactive / person_former, 400 person_unnamed): its toast, else null. */
export function personRefusal(err) {
  const code = err?.body?.error;
  const name = err?.body?.person?.label;
  if (code === "person_inactive") return `${name || "That person"} was marked inactive. Pick someone else, or ask a PM.`;
  if (code === "person_former") return `${name || "That person"} left NYA. Pick someone else, or ask a PM.`;
  if (code === "person_unnamed") return "That person needs a name before they can be assigned. Add it on Project setup.";
  return null;
}

/** Keys the grid leaves to an open Person editor (it would otherwise navigate or end editing). */
export const PERSON_KEYS = new Set([
  "Enter", "Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown", "Backspace", "Delete",
]);
