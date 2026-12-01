// Where focus goes when a dialog closes.

/** The Needs review heading: a focus target when the RFI row that opened the panel has moved. */
export const REVIEW_HEADING_ID = "review-panel-heading";

const usable = (el) => !!el && el.isConnected && typeof el.focus === "function";

/**
 * The element that opened the dialog if it is still on the page, else the first usable
 * fallback (e.g. the grid's focused cell or a list heading, when the opener's row moved after
 * a decision), else null. `fallbacks` is called only when needed.
 */
export function pickFocusTarget(saved, fallbacks) {
  if (usable(saved)) return saved;
  for (const el of fallbacks?.() || []) {
    if (usable(el)) return el;
  }
  return null;
}
