// The "Choose a project" screen: when it opens, how each project is described on it, and what
// the header offers to get back to it. Pure functions; the components only render the result.
//
// A fresh Microsoft sign-in in this tab (MSAL's LOGIN_SUCCESS, see main.jsx) leaves a one-shot
// flag in sessionStorage. The workspace takes it once the project list has loaded: the picker
// opens instead of the last project, unless the URL names a project the user can see.

import { pickProjectId, reconcileProject } from "./projects.js";

const FRESH_SIGN_IN_KEY = "cadm:freshSignIn";

/** Remember that a Microsoft sign-in just completed in this tab. */
export function markFreshSignIn() {
  try {
    sessionStorage.setItem(FRESH_SIGN_IN_KEY, "1");
  } catch {
    /* storage blocked: the app opens the last project, as before */
  }
}

/** Whether a sign-in just completed in this tab; clears the flag, so it is true at most once. */
export function takeFreshSignIn() {
  try {
    const fresh = sessionStorage.getItem(FRESH_SIGN_IN_KEY) === "1";
    sessionStorage.removeItem(FRESH_SIGN_IN_KEY);
    return fresh;
  } catch {
    return false;
  }
}

/**
 * The project to open once the list has loaded, or null for the picker.
 * A visible URL project always opens; after a fresh sign-in the user chooses (even with a
 * single project); otherwise the last used, else the first active project.
 */
export function startProjectId(projects, { urlId = null, storedId = null, freshSignIn = false } = {}) {
  if (!Array.isArray(projects) || projects.length === 0) return null;
  if (urlId && projects.some((p) => p.id === urlId)) return urlId;
  if (freshSignIn) return null;
  return pickProjectId(projects, null, storedId);
}

export const LINK_UNAVAILABLE_NOTICE = {
  message: "That project isn't available to your account.",
  kind: "warning",
};

/**
 * The notice for the first screen: when the URL named a project the user can't see and the
 * picker opens instead, say so (never naming the project or its id). Otherwise null.
 */
export function startNotice(projects, opts = {}) {
  const { urlId = null } = opts;
  if (!urlId) return null;
  if (Array.isArray(projects) && projects.some((p) => p.id === urlId)) return null;
  return startProjectId(projects, opts) === null ? LINK_UNAVAILABLE_NOTICE : null;
}

/**
 * After a background re-read of the project list (a project route answered 404/403): keep
 * `currentId` if still visible, else move to another project - but on the picker (no project
 * selected) nothing moves; the user is choosing.
 */
export function afterRecheck(projects, currentId) {
  if (!currentId) return { projectId: null, gone: false };
  return reconcileProject(projects, currentId);
}

const ROLE_LABELS = { admin: "Admin", principal: "Principal", pm: "PM", staff: "Staff" };
const STATUS = {
  active: { label: "Active", tone: "active" },
  setup: { label: "Setting up", tone: "setup" },
  archived: { label: "Archived", tone: "archived" },
};
const STATUS_ORDER = { active: 0, setup: 1, archived: 2 };

/**
 * What a project's row on the picker says: its name, its status and the user's role on it.
 * Never the id. Unknown roles and statuses get no label rather than a raw code.
 */
export function describeProject(project, lastId = null) {
  const status = STATUS[project?.status] ?? null;
  return {
    id: project?.id ?? null, // React key and the value handed back on choose; never rendered
    name: (project?.name || "").trim() || "Untitled project",
    status: status?.label ?? null,
    tone: status?.tone ?? "unknown",
    archived: project?.status === "archived",
    role: ROLE_LABELS[project?.role] ?? null,
    lastOpened: !!lastId && project?.id === lastId,
  };
}

const byName = (a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true });

/**
 * The picker's rows: active projects first, then ones being set up, then archived (only
 * present when the API returned them), each group by name.
 */
export function pickerEntries(projects, lastId = null) {
  if (!Array.isArray(projects)) return [];
  return projects
    .map((p) => ({ entry: describeProject(p, lastId), rank: STATUS_ORDER[p?.status] ?? 1 }))
    .sort((a, b) => a.rank - b.rank || byName(a.entry, b.entry))
    .map(({ entry }) => entry);
}

/** The picker shows a name filter once the list is longer than this. */
export const FILTER_THRESHOLD = 8;

/** Rows whose name contains every word of `query` (case-insensitive). */
export function filterEntries(entries, query) {
  const words = String(query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return entries;
  return entries.filter((e) => {
    const name = e.name.toLowerCase();
    return words.every((w) => name.includes(w));
  });
}

/** The picker's heading: a request to choose, or a plain statement when there is nothing to choose. */
export function pickerHeading(entries) {
  return entries.length === 0 ? "No projects yet" : "Choose a project";
}

/** One plain line under the picker's heading. */
export function pickerSummary(entries, { canCreate = false } = {}) {
  if (entries.length === 0) {
    return canCreate
      ? "There are no projects yet. Create the first one to start bringing in RFIs."
      : "You aren't on any projects yet. Ask your project's PM or an Admin to add you.";
  }
  if (entries.length === 1) return "You have access to one project.";
  return `You have access to ${entries.length} projects.`;
}

/**
 * Which actions the header's project switcher shows next to the project name: back to the
 * picker, the current project's setup (needs `manage_members`), a new project (Admins).
 */
export function switcherActions({ canShowAll = false, canOpenSetup = false, canCreate = false } = {}) {
  const actions = [];
  if (canShowAll) actions.push("all");
  if (canOpenSetup) actions.push("setup");
  if (canCreate) actions.push("new");
  return actions;
}
