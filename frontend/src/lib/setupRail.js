// The setup rail's "On this page" list and its scroll-spy, and the one warning row it shows
// once the project is set up. Pure: the page says which sections it renders, the component
// feeds the IntersectionObserver entries in.
import { kindUi } from "./itemKinds.js";
import { kindStatuses } from "./syncStatus.js";

/**
 * Every section the setup page can show, in page order: {id, label, group}. `group` puts the
 * rail's "On this page" list under short headings (see `SECTION_GROUPS`).
 */
export const PAGE_SECTIONS = Object.freeze([
  { id: "details", label: "Details", group: "connect" },
  { id: "acc", label: "ACC", group: "connect" },
  { id: "document-types", label: "Document types", group: "connect" },
  { id: "people", label: "People", group: "team" },
  { id: "fields", label: "Fields", group: "data" },
  { id: "archived-columns", label: "Archived NYA columns", group: "data" },
  { id: "log-formats", label: "Log formats", group: "data" },
  { id: "views", label: "Views", group: "views" },
  { id: "rules", label: "Scope, received, tags", group: "views" },
  { id: "highlights", label: "Highlight rules", group: "views" },
  { id: "project-status", label: "Project status", group: "project" },
  { id: "delete-project", label: "Delete project", group: "project", danger: true },
]);

/** The rail's headings, in page order. */
export const SECTION_GROUPS = Object.freeze([
  { id: "connect", label: "Connect" },
  { id: "team", label: "Team" },
  { id: "data", label: "Data" },
  { id: "views", label: "Views and rules" },
  { id: "project", label: "Project" },
]);

/** `sections` ({id, label, group?}) under their headings: [{id, label, sections}], empty groups left out. */
export function groupSections(sections) {
  const list = Array.isArray(sections) ? sections : [];
  const groupOf = (s) => s.group || PAGE_SECTIONS.find((p) => p.id === s.id)?.group || "other";
  const out = SECTION_GROUPS.map((g) => ({ ...g, sections: list.filter((s) => groupOf(s) === g.id) }));
  const other = list.filter((s) => !SECTION_GROUPS.some((g) => g.id === groupOf(s)));
  if (other.length) out.push({ id: "other", label: "More", sections: other });
  return out.filter((g) => g.sections.length);
}

// checklist step targets inside a listed section (the step links to a part of it)
const TARGET_SECTION = { connection: "acc", "acc-project": "acc" };

/**
 * Each section's setup status from the checklist steps (null = none): "attention" when a
 * step there couldn't be checked, else "todo" when a required step there is open, else "done"
 * when every step there is done; a section with a step still checking gets none yet.
 */
export function sectionStatuses(steps) {
  const by = {};
  for (const s of Array.isArray(steps) ? steps : []) {
    const id = TARGET_SECTION[s?.target] || s?.target;
    if (!id) continue;
    (by[id] ||= []).push(s);
  }
  const out = {};
  for (const [id, list] of Object.entries(by)) {
    if (list.some((s) => s.state === "unknown")) out[id] = "attention";
    else if (list.some((s) => s.state === "checking")) continue;
    else if (list.some((s) => s.state === "todo" && !s.optional)) out[id] = "todo";
    else if (list.every((s) => s.state === "done")) out[id] = "done";
  }
  return out;
}

/** Words for a section status (screen readers; never colour alone). */
export const SECTION_STATUS_WORDS = Object.freeze({ done: "done", todo: "to do", attention: "needs attention" });

export const ON_THIS_PAGE = "On this page";

/** The sections of `PAGE_SECTIONS` whose ids are in `shown` (a Set or array), in page order. */
export function pageSections(shown) {
  const set = shown instanceof Set ? shown : new Set(shown || []);
  return PAGE_SECTIONS.filter((s) => set.has(s.id));
}

/**
 * The section in view: of the sections now intersecting the spy's band (the top 40% of the
 * viewport), the first in page order; else `previous` (a section taller than the band keeps
 * its mark while it scrolls through). `visible`: a Set of ids intersecting now.
 */
export function activeSection(order, visible, previous = null) {
  const hit = order.find((id) => visible.has(id));
  return hit || previous;
}

/**
 * The rail's warning row on an active project, when something needs action: {text,
 * target} or null. The ACC connection gone first, else the first enabled kind whose sync fails
 * (the sync status line's problem, linking to it).
 */
export function railWarning(project, now = new Date()) {
  if (!project || project.status !== "active") return null;
  const conn = project.connection;
  if (conn && conn.connected === false) return { text: "ACC disconnected. Reconnect it to keep syncing.", target: "connection" };
  const failing = kindStatuses(project, now).find((l) => l.status.state === "failing");
  if (failing) return { text: `${kindUi(failing.kind).nounPlural}: sync failing. ${failing.status.reason}`, target: "sync-status" };
  return null;
}
