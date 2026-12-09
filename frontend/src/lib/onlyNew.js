import { kindUi } from "./itemKinds.js";

// "Only new and updated": the table filter over the per-user New / Updated tags (`newState`,
// the same field the tags under the RFI # / Submittal # read). Pure helpers; MainPage holds the
// state, remembered per user and view in this browser (`uiPrefs`).

export const ONLY_NEW = "Only new and updated";

/** Whether a row carries the New or Updated tag for this user. */
export const isNewOrUpdated = (row) => row?.newState === "new" || row?.newState === "updated";

/** The rows the table shows with the filter on (all of them when off). */
export function filterOnlyNew(rows, on) {
  const list = rows || [];
  return on ? list.filter(isNewOrUpdated) : list;
}

/** The uiPrefs name of the toggle for one view of one project. */
export const onlyNewPref = (projectId, viewId) => `onlyNew:${projectId || ""}:${viewId || ""}`;

/**
 * The table's empty message while the filter is on: nothing new (or, with highlight chips also
 * on, nothing new among the highlighted rows), and how to see everything again.
 * `ui` = the item kind's words (`useItemKind()`; the default kind's when absent).
 */
export function onlyNewEmpty(ui = {}, { highlighted = false } = {}) {
  const many = ui.countMany || kindUi().countMany;
  const what = highlighted ? `No highlighted ${many} are new or updated for you.` : "Nothing new or updated for you in this view.";
  return `${what} Turn off "${ONLY_NEW}" to see all ${many}.`;
}
