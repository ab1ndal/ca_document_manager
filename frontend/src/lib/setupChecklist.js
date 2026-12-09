// The setup steps of a project being set up (the setup rail): which are done, from data the
// setup page loads (the project detail, the People list, the Fields catalog, the views). The
// steps follow the project's source (ACC: connect, choose the ACC project) and its enabled
// document types (one line per type where a step is per type). Pure, so the words and the
// "Make project active" gate are testable. No ids ever reach the text.

import { can } from "./projects.js";
import { formatDateTime } from "./dates.js";
import { DEFAULT_KIND, kindUi } from "./itemKinds.js";
import { enabledKinds } from "./kindLocation.js";
import { knownSource } from "./sources.js";

export const CHECKLIST_TITLE = "Set up this project";
export const ACTIVATE_LABEL = "Make project active";
export const READY_TEXT = "Everyone on the project can then work with it.";

/**
 * `missingNames` when the server has no fields list yet (GET /fields 404): the optional
 * "Name the fields" step is left out rather than shown as "couldn't check".
 */
export const FIELDS_UNAVAILABLE = "unavailable";

/**
 * `imports` when the server can't tell whether an ACC export was imported: the optional
 * "Import the ACC export(s)" step is left out rather than reading "checking" for good.
 */
export const IMPORTS_UNAVAILABLE = "unavailable";

const CHECKING = "Checking…";
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const sentence = (s) => `${s.charAt(0).toUpperCase()}${s.slice(1)}${/[.…]$/.test(s) ? "" : "."}`;

/** Whether the steps show: the project is being set up and the user can manage it. */
export function showChecklist(project) {
  return project?.status === "setup" && can(project, "manage_project");
}

const step = (key, title, target, state, text, optional = false) => ({ key, title, target, state, text, optional });

/**
 * One step made of one part per document type: `part(kind)` -> {state, text} (`text` a short
 * phrase). The step is "unknown" when a part is, else "checking" when a part is, else "done"
 * when every part is, else "todo". One type: its phrase as a sentence; several: one line per
 * type, "RFIs: ...\nSubmittals: ..." (the rail shows each on its own line).
 */
function perKind(key, title, target, kinds, part, optional = false) {
  const parts = kinds.map((k) => ({ kind: k, ...part(k) }));
  const states = parts.map((p) => p.state);
  const state = states.includes("unknown")
    ? "unknown"
    : states.includes("checking")
      ? "checking"
      : states.every((s) => s === "done")
        ? "done"
        : "todo";
  const text =
    parts.length === 1
      ? sentence(parts[0].text)
      : parts.map((p) => `${kindUi(p.kind).nounPlural}: ${p.text}`).join("\n");
  return step(key, title, target, state, text, optional);
}

const checking = { state: "checking", text: "checking…" };
const UNIT_WORDS = { business: ["business day", "business days"], calendar: ["calendar day", "calendar days"] };
const daysText = (days, unit) => {
  const [one, many] = UNIT_WORDS[unit] || UNIT_WORDS.business;
  return plural(days, one, many);
};

function accSteps(project, detailReady) {
  if (!detailReady) {
    return [
      step("connect", "Connect ACC", "connection", "checking", CHECKING),
      step("platform", "Choose the ACC project", "acc-project", "checking", CHECKING),
    ];
  }
  const conn = project?.connection || {};
  const account = conn.accountName || conn.accountEmail || "";
  const hasPlatform = !!project?.platformProject;
  let connect;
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
  const platform = hasPlatform
    ? step("platform", "Choose the ACC project", "acc-project", "done", project.platformProject.name || "ACC project chosen.")
    : step("platform", "Choose the ACC project", "acc-project", "todo", "Pick which ACC project this one syncs from.");
  return [connect, platform];
}

/** A document type's first read: RFIs from `project.sync`, other types from `project.kinds.<kind>`. */
function syncPart(project, kind) {
  if (kind === DEFAULT_KIND) {
    const sync = project?.sync || {};
    const last = [sync.lastIncrementalSuccessAt, sync.lastFullSuccessAt]
      .filter(Boolean)
      .sort((a, b) => new Date(b) - new Date(a))[0];
    if (last) return { state: "done", text: `last synced ${formatDateTime(last)}` };
    if (sync.running) return { state: "todo", text: "syncing now…" };
    return { state: "todo", text: "not synced yet" };
  }
  const k = project?.kinds?.[kind];
  if (!k) return checking;
  if (k.detailCompleteAt) return { state: "done", text: `first read done ${formatDateTime(k.detailCompleteAt)}` };
  if (k.running || k.firstReadRunning) return { state: "todo", text: "reading now…" };
  return { state: "todo", text: "not read yet" };
}

/**
 * The steps, in order: [{key, title, target, state, text, optional}]. `state` is "done",
 * "todo", "checking" (its data is still loading, or the server doesn't answer it yet) or
 * "unknown" (its data failed to load); `target` the id of the section that does it.
 *
 * Inputs: `project` (the detail: source, connection, platformProject, sync, kinds),
 * `detailReady` (the detail has loaded), `members` (array; null while loading; false when it
 * failed to load), `missingNames` (fields holding values with no name; undefined while
 * loading, null when the fields could not be loaded, FIELDS_UNAVAILABLE when the server has no
 * fields list: no step), and per document type (`{<kind>: value}`; a missing map or kind reads
 * "checking", never "done"): `views` (the shared views: array; null while loading; false when
 * they failed to load), `checks` (the ACC read check: {ok}), `reviewTimes` ({days, unit,
 * saved}; false = failed to load), `imports` (true once an ACC export was imported;
 * IMPORTS_UNAVAILABLE = no step). A check `null` = never run ("todo"). `kinds` defaults to the
 * project's enabled document types.
 */
export function checklistSteps({
  project,
  detailReady,
  members,
  missingNames,
  views,
  kinds = enabledKinds(project),
  checks,
  reviewTimes,
  imports,
}) {
  const source = knownSource(project);
  const steps = [];
  if (source?.steps.includes("connect")) steps.push(...accSteps(project, detailReady));

  steps.push(
    perKind("types", "Document types", "document-types", kinds, (k) => {
      const c = checks?.[k];
      if (c === undefined) return checking;
      if (c === null) return { state: "todo", text: "ACC access not checked yet" };
      return c.ok
        ? { state: "done", text: "can be read" }
        : { state: "todo", text: `the connected account can't read ${kindUi(k).countMany}` };
    })
  );

  let pm;
  if (members === null || members === undefined) pm = step("pm", "Add a PM", "people", "checking", CHECKING);
  else if (members === false) pm = step("pm", "Add a PM", "people", "unknown", "Couldn't check — the people list didn't load.");
  else {
    const n = members.filter((m) => m?.role === "pm").length;
    pm = n
      ? step("pm", "Add a PM", "people", "done", `${plural(n, "PM")} on the project.`)
      : step("pm", "Add a PM", "people", "todo", "Add at least one person with the PM role.");
  }
  steps.push(pm);

  steps.push(
    perKind("review", kinds.length > 1 ? "NYA review times" : "NYA review time", "document-types", kinds, (k) => {
      const t = reviewTimes?.[k];
      if (t === false) return { state: "unknown", text: "couldn't check, the review time didn't load" };
      if (!t) return checking;
      if (t.saved) return { state: "done", text: daysText(t.days, t.unit) };
      return { state: "todo", text: t.days ? `not set yet (using ${daysText(t.days, t.unit)})` : "not set yet" };
    })
  );

  steps.push(
    perKind("sync", "First sync done", "connection", kinds, (k) => (detailReady ? syncPart(project, k) : checking))
  );

  steps.push(
    perKind("views", "Create the views", "views", kinds, (k) => {
      const v = views?.[k];
      if (v === null || v === undefined) return checking;
      if (v === false) return { state: "unknown", text: "couldn't check, the views didn't load" };
      if (!v.length) return { state: "todo", text: `pick a starting set of views for the ${kindUi(k).countOne} list` };
      const names = v.map((x) => x?.name).filter(Boolean);
      const shown = names.slice(0, 2).join(", ") + (names.length > 2 ? "…" : "");
      return { state: "done", text: `${plural(v.length, "view")}: ${shown}` };
    })
  );

  if (imports !== IMPORTS_UNAVAILABLE) steps.push(
    perKind(
      "imports",
      kinds.length > 1 ? "Import the ACC exports" : "Import the ACC export",
      "fields",
      kinds,
      (k) => {
        const done = imports?.[k];
        if (done === undefined || done === null) return checking;
        return done ? { state: "done", text: "imported" } : { state: "todo", text: "not imported yet" };
      },
      true
    )
  );

  if (missingNames === FIELDS_UNAVAILABLE) return steps;

  let fields;
  if (missingNames === undefined) fields = step("fields", "Name the fields", "fields", "checking", CHECKING, true);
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
  steps.push(fields);
  return steps;
}

/** Every required step is done (optional ones never block). */
export function readyToActivate(steps) {
  return steps.filter((s) => !s.optional).every((s) => s.state === "done");
}

/** {done, total} over the required steps. */
export function progress(steps) {
  const required = steps.filter((s) => !s.optional);
  return { done: required.filter((s) => s.state === "done").length, total: required.length };
}

/** "3 of 7 done" over the required steps. */
export function progressText(steps) {
  const { done, total } = progress(steps);
  return `${done} of ${total} done`;
}

/** The hint under a disabled "Make project active": "Finish steps 1–7 first." (required steps come first). */
export function readyHint(steps) {
  const { total } = progress(steps);
  return total === 1 ? "Finish step 1 first." : `Finish steps 1–${total} first.`;
}

/** The first open step (the current one), or null when every step is done or checking. */
export function currentStep(steps) {
  return steps.find((s) => s.state === "todo" || s.state === "unknown") || null;
}
