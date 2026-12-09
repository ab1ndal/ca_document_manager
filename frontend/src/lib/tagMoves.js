// Setup -> Tags save preview: a tag set change that moves RFIs between buckets answers 409
// `moves_pending` and saves only when resent with `confirm: true`. Words only (RFI numbers and
// view names), never ids.

const MOVE_WORDS = { included: "Listed", review: "Needs review", "not listed": "Not listed" };
const plural = (n, one, many) => `${Number(n).toLocaleString("en-US")} ${n === 1 ? one : many}`;

/** The 409 body of a save that needs a confirm, or null. */
export function movesPending(err) {
  const body = err?.body;
  return err?.status === 409 && body?.error === "moves_pending" ? body : null;
}

/** The dialog's title: "3 RFIs would move in 2 views". */
export const movesTitle = (body) =>
  `${plural(Number(body?.rfis) || 0, "RFI", "RFIs")} would move in ${plural(Number(body?.views) || 0, "view", "views")}`;

/** One RFI's move in words: "RFI 05221: Listed → Needs review". */
export function moveLine(m) {
  const word = (s) => MOVE_WORDS[s] ?? String(s ?? "");
  return `RFI ${m?.number ?? ""}: ${word(m?.from)} → ${word(m?.to)}`;
}

/** The per-view list: [{view, count, lines, more}]. */
export function moveGroups(body) {
  return (Array.isArray(body?.moves) ? body.moves : []).map((v) => ({
    view: String(v?.view ?? ""),
    count: Number(v?.count) || 0,
    lines: (Array.isArray(v?.rfis) ? v.rfis : []).map(moveLine),
    more: Number(v?.more) || 0,
  }));
}

/** The toast after a save: "Saved. 3 RFIs moved in 2 views." (plain "Saved" when none moved). */
export function movedToastText(moved) {
  const rfis = Number(moved?.rfis) || 0;
  if (!rfis) return "Saved";
  return `Saved. ${plural(rfis, "RFI", "RFIs")} moved in ${plural(Number(moved?.views) || 0, "view", "views")}.`;
}

export const MOVES_NOT_SAVED = "Not saved yet: this change moves RFIs between views. Check the list and confirm.";
export const MOVES_CONFIRM = "Save and move them";
export const MOVES_HELP =
  "The views read labels with the new tag sets, so these RFIs change place. Nothing is saved until you confirm.";
