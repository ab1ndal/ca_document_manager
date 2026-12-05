// The "Set up this project" checklist on the setup page: which steps are done, from data the
// page already loads (the project detail, the People list, the Fields catalog). Pure, so the
// words and the "Make project active" gate are testable. No ids ever reach the text.

import { can } from "./projects.js";
import { formatDateTime } from "./dates.js";

export const CHECKLIST_TITLE = "Set up this project";
export const READY_STEPS_HINT = "Finish steps 1–5 first.";
export const ACTIVATE_LABEL = "Make project active";

/**
 * `missingNames` when the server has no fields list yet (GET /fields 404): the optional
 * "Name the fields" step is left out rather than shown as "couldn't check".
 */
export const FIELDS_UNAVAILABLE = "unavailable";

const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** Whether the checklist shows: the project is being set up and the user can manage it. */
export function showChecklist(project) {
  return project?.status === "setup" && can(project, "manage_project");
}

const step = (key, title, target, state, text, optional = false) => ({ key, title, target, state, text, optional });

/**
 * The steps, in order: [{key, title, target, state, text, optional}]. `state` is "done",
 * "todo", "checking" (its data is still loading) or "unknown" (its data failed to load);
 * `target` the id of the section that does it.
 *
 * Inputs: `project` (the detail: connection, platformProject, sync), `detailReady` (the detail
 * has loaded), `members` (array; null while loading; false when it failed to load),
 * `missingNames` (fields holding values with no name; undefined while loading, null when the
 * fields could not be loaded, FIELDS_UNAVAILABLE when the server has no fields list: no step),
 * `views` (the shared views from GET /views, array; null while loading; false when it failed).
 */
export function checklistSteps({ project, detailReady, members, missingNames, views = null }) {
  const conn = project?.connection || {};
  const account = conn.accountName || conn.accountEmail || "";
  const hasPlatform = !!project?.platformProject;
  const sync = project?.sync || {};
  const lastSync = [sync.lastIncrementalSuccessAt, sync.lastFullSuccessAt]
    .filter(Boolean)
    .sort((a, b) => new Date(b) - new Date(a))[0];

  let connect;
  let platform;
  let synced;
  if (!detailReady) {
    connect = step("connect", "Connect ACC", "connection", "checking", "Checking…");
    platform = step("platform", "Choose the ACC project", "acc-project", "checking", "Checking…");
    synced = step("sync", "First sync done", "connection", "checking", "Checking…");
  } else {
    if (conn.connected && account) connect = step("connect", "Connect ACC", "connection", "done", `Connected as ${account}.`);
    else if (conn.connected) {
      connect = step(
        "connect",
        "Connect ACC",
        "connection",
        "todo",
        hasPlatform
          ? "Connected, but not confirmed for this ACC project — reconnect to confirm it."
          : "Connected. The account is confirmed once the ACC project is chosen."
      );
    } else connect = step("connect", "Connect ACC", "connection", "todo", "Sign in to ACC for this project.");

    platform = hasPlatform
      ? step("platform", "Choose the ACC project", "acc-project", "done", project.platformProject.name || "ACC project chosen.")
      : step("platform", "Choose the ACC project", "acc-project", "todo", "Pick which ACC project this one syncs from.");

    synced = lastSync
      ? step("sync", "First sync done", "connection", "done", `Last synced ${formatDateTime(lastSync)}.`)
      : step("sync", "First sync done", "connection", "todo", "Syncs run on their own once ACC is connected and the project is chosen.");
  }

  let pm;
  if (members === null || members === undefined) pm = step("pm", "Add a PM", "people", "checking", "Checking…");
  else if (members === false) pm = step("pm", "Add a PM", "people", "unknown", "Couldn't check — the people list didn't load.");
  else {
    const n = members.filter((m) => m?.role === "pm").length;
    pm = n
      ? step("pm", "Add a PM", "people", "done", `${plural(n, "PM")} on the project.`)
      : step("pm", "Add a PM", "people", "todo", "Add at least one person with the PM role.");
  }

  let viewsStep;
  if (views === null || views === undefined) viewsStep = step("views", "Create the views", "views", "checking", "Checking…");
  else if (views === false) viewsStep = step("views", "Create the views", "views", "unknown", "Couldn't check — the views didn't load.");
  else if (!views.length) viewsStep = step("views", "Create the views", "views", "todo", "Pick a starting set of views for the RFI list.");
  else {
    const names = views.map((v) => v?.name).filter(Boolean);
    const shown = names.slice(0, 2).join(", ") + (names.length > 2 ? "…" : "");
    viewsStep = step("views", "Create the views", "views", "done", `${plural(views.length, "view")}: ${shown}`);
  }

  if (missingNames === FIELDS_UNAVAILABLE) return [connect, platform, pm, synced, viewsStep];

  let fields;
  if (missingNames === undefined) fields = step("fields", "Name the fields", "fields", "checking", "Checking…", true);
  else if (missingNames === null) fields = step("fields", "Name the fields", "fields", "unknown", "Couldn't check — the fields didn't load.", true);
  else if (missingNames > 0) {
    fields = step(
      "fields",
      "Name the fields",
      "fields",
      "todo",
      `${plural(missingNames, "field")} ${missingNames === 1 ? "holds" : "hold"} values but ${missingNames === 1 ? "has" : "have"} no name.`,
      true
    );
  } else fields = step("fields", "Name the fields", "fields", "done", "Every field with values has a name.", true);

  return [connect, platform, pm, synced, viewsStep, fields];
}

/** Steps 1-5 (every required step) are done. */
export function readyToActivate(steps) {
  return steps.filter((s) => !s.optional).every((s) => s.state === "done");
}

/** "3 of 4 done" over the required steps. */
export function progressText(steps) {
  const required = steps.filter((s) => !s.optional);
  return `${required.filter((s) => s.state === "done").length} of ${required.length} done`;
}
