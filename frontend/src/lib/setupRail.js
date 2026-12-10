// The setup rail's "On this page" list and its scroll-spy, and the one warning row it shows
// once the project is set up. Pure except `sectionOf` (reads the DOM): the page says which
// sections it renders, the component feeds the sections' screen positions in.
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

// The spy's reading line, as a share of the viewport height from its top.
export const SPY_LINE = 0.3;

/**
 * The section in view, from where each section is on screen: `boxes` in page order, each
 * `{id, top, bottom}` (viewport pixels, `getBoundingClientRect`) or null (not on the page).
 * The last section whose top has passed the reading line (`SPY_LINE` of `viewportHeight`);
 * none yet: the first one; at the bottom of the page (`atBottom`, nothing can scroll further)
 * the last section whose top is on screen, so short closing sections still get the mark.
 * Null when no section is on the page.
 */
export function sectionAt(boxes, viewportHeight, atBottom = false) {
  const shown = (boxes || []).filter(Boolean);
  if (!shown.length) return null;
  if (atBottom) {
    const onScreen = shown.filter((b) => b.top < viewportHeight && b.bottom > 0);
    if (onScreen.length) return onScreen[onScreen.length - 1].id;
  }
  const line = viewportHeight * SPY_LINE;
  let hit = shown[0].id;
  for (const b of shown) if (b.top <= line) hit = b.id;
  return hit;
}

/**
 * The page section that holds element `id` (a step's target may sit inside a section, e.g.
 * "connection" in "acc"): `id` itself when it is one of `sectionIds`, else its nearest
 * ancestor with one of them; null when neither.
 */
export function sectionOf(id, sectionIds) {
  const ids = new Set(sectionIds || []);
  if (ids.has(id)) return id;
  let el = typeof document === "undefined" ? null : document.getElementById(id)?.parentElement;
  while (el) {
    if (el.id && ids.has(el.id)) return el.id;
    el = el.parentElement;
  }
  return null;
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
