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

/**
 * Scroll to the page section with this id and move focus to it (sections that are link targets
 * take focus with tabIndex -1), so keyboard and screen-reader users continue from there. Smooth
 * unless the user prefers reduced motion. Returns false when no such section is on the page.
 */
export function goToSection(id, { smooth = true } = {}) {
  const el = id ? document.getElementById(id) : null;
  if (!el) return false;
  const reduce = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  el.scrollIntoView?.({ behavior: smooth && !reduce ? "smooth" : "auto", block: "start" });
  if (typeof el.focus === "function") el.focus({ preventScroll: true });
  return true;
}
