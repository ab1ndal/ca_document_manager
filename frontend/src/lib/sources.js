// Where a project's RFIs and submittals come from (the project's `source`, stored as
// `projects.connector`). Picked once in the New project dialog, never changed later; it decides
// which setup steps show. Only ACC can be picked today: the others are listed, inactive, so
// people see what is coming. The backend keeps its own list (`PROJECT_CONNECTORS`); adding a
// source is code on both sides. Pure; no ids reach the words.

const freeze = Object.freeze;

/** The source of new projects (and of a project whose detail names none: an older server). */
export const DEFAULT_SOURCE = "acc";

export const SOURCE_LABEL = "Where do this project's RFIs and submittals come from?";
export const SOURCE_HELP = "Picks the setup steps. It can't be changed later.";
export const COMING_LATER = "Coming later";
export const UNKNOWN_SOURCE_TEXT = "This project's source isn't supported by this version of the app.";

/**
 * `steps`: the source's own setup steps (keys `checklistSteps` knows), in order.
 * `nextSteps`: the New project dialog's description once the source is picked.
 */
export const SOURCES = freeze([
  freeze({
    id: "acc",
    name: "Autodesk Construction Cloud (ACC)",
    available: true,
    steps: freeze(["connect", "platform"]),
    nextSteps: "It starts in Setting up. Next you'll connect ACC, choose the ACC project and add people.",
  }),
  freeze({ id: "procore", name: "Procore", available: false, steps: freeze([]) }),
  freeze({ id: "email", name: "Email / PDF", available: false, steps: freeze([]) }),
  freeze({ id: "excel", name: "Excel log", available: false, steps: freeze([]) }),
]);

/** The source with this id, or null. */
export const findSource = (id) => SOURCES.find((s) => s.id === id) || null;

/** Whether a source can be picked for a new project. */
export const isPickable = (id) => !!findSource(id)?.available;

/**
 * A project's source id: `source`, else `connector` (both answered by newer servers), else
 * ACC (an older server answers neither; every project it has is an ACC one).
 */
export function projectSource(project) {
  const id = project?.source ?? project?.connector;
  return typeof id === "string" && id ? id : DEFAULT_SOURCE;
}

/**
 * The project's source when this version of the app can set it up, else null (the setup page
 * then says `UNKNOWN_SOURCE_TEXT` and shows no source steps).
 */
export function knownSource(project) {
  const s = findSource(projectSource(project));
  return s?.available ? s : null;
}
