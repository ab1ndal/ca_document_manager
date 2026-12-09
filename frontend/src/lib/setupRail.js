// The setup rail's "On this page" list and its scroll-spy, and the one warning row it shows
// once the project is set up. Pure: the page says which sections it renders, the component
// feeds the IntersectionObserver entries in.
import { kindUi } from "./itemKinds.js";
import { kindStatuses } from "./syncStatus.js";

/** Every section the setup page can show, in page order: {id, label}. */
export const PAGE_SECTIONS = Object.freeze([
  { id: "details", label: "Details" },
  { id: "acc", label: "ACC" },
  { id: "document-types", label: "Document types" },
  { id: "people", label: "People" },
  { id: "fields", label: "Fields" },
  { id: "archived-columns", label: "Archived NYA columns" },
  { id: "log-formats", label: "Log formats" },
  { id: "views", label: "Views" },
  { id: "rules", label: "Scope, Received by NYA, Tags" },
  { id: "highlights", label: "Highlight rules" },
  { id: "project-status", label: "Project status" },
  { id: "delete-project", label: "Delete project" },
]);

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
