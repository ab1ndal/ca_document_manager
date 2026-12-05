// The RFI page of a project with no views yet: who can fix it, and how.
// Pure, so the words are testable.

export const EMPTY_VIEWS_TITLE = "No views yet";
export const OPEN_SETUP_LABEL = "Open project setup";

/**
 * `{title, body, button}`: people who can open the setup page (`manage_members`) get the way
 * there; everyone else (Staff included) learns who sets it up, with no button.
 */
export function emptyViewsText({ canManageMembers }) {
  return canManageMembers
    ? { title: EMPTY_VIEWS_TITLE, body: "Create the first views in Project setup.", button: OPEN_SETUP_LABEL }
    : { title: EMPTY_VIEWS_TITLE, body: "A PM or admin sets up this project's views.", button: null };
}

/** Show the empty state only from a fresh listing (never the cached copy) that has no view. */
export function showEmptyViews({ fresh, listing }) {
  return !!fresh && Array.isArray(listing?.views) && listing.views.length === 0;
}
