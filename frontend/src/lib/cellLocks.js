// NYA cell edit locks on the client (plan 2026-12-06-cell-lock-live-updates.md, Task 5): the
// words, the pure lock state kept from the live stream, the idle phases of the holder's editor
// and what an acquire answer means. No I/O. Lock times are TTLs counted from when an event was
// received, so the browser clock is never compared with the server's. Holders are display
// names only ("A teammate" without one); never ids, emails, "lock", "lease" or "session".
import { NYA_PREFIX } from "@/lib/internalColumns";

export const LOCK_TTL_MS = 20000;
export const LOCK_HEARTBEAT_MS = 7000;
/** The countdown shows from 10 s idle (20 s left, WCAG 2.2.1); at 30 s the editor saves. */
export const LOCK_IDLE_WARN_MS = 10000;
export const LOCK_IDLE_MS = 30000;
/** Countdown seconds announced to screen readers (the rest stay silent). */
export const IDLE_ANNOUNCE_AT = [20, 10, 5];

export const TEAMMATE = "A teammate";
const nameOf = (name) => (typeof name === "string" && name.trim() ? name.trim() : TEAMMATE);

// ------------------------------------------------------------------ words

export const editingLine = (name) => `${nameOf(name)} is editing`;
export const editingTip = (name) => `${nameOf(name)} is editing this cell. You can edit it when they finish.`;
export const lockedToast = (name) => `${nameOf(name)} is editing this cell right now. Try again when they finish.`;
export const TAKE_OVER_HINT = "Press Enter to take over";
export const EDIT_HERE_HINT = "Press Enter to edit here";
export const OTHER_TAB_LINE = "Editing in your other tab";
export const EDIT_HERE = "Edit here";
export const OTHER_TAB_TOAST = "You're editing this cell in another tab.";
export const refusedToast = (name) => `${nameOf(name)} started editing first. Your text is kept: Retry when they finish.`;
export const countdownText = (seconds) => `Saving in ${seconds} s. Press any key to keep editing.`;
export const IDLE_SAVED = "Saved. Others can edit this cell now.";
export const IDLE_CLOSED = "Closed. Others can edit this cell now.";
/** An editor opened by a click and left without any input closes unsaved after the idle time. */
export const IDLE_UNUSED = "Closed without changes.";
export const takenOverToast = (name) => `${nameOf(name)} took over this cell. Your text is kept: Review.`;
export const TAKEN_OVER_BY_YOU = "You continued in another tab. Your text here is kept: Review.";
export const finishedLine = (name) => `${nameOf(name)} finished. Retry or Review`;
export const panelChangedLine = (name) => `Changed by ${nameOf(name)}. Your text is kept`;
export const TAKE_OVER = "Take over editing";
export const takeOverTitle = (name) => `Take over from ${nameOf(name)}?`;
export const TAKE_OVER_BODY = "Their text that isn't saved stays with them and they'll see that you took over.";
export const TAKE_OVER_CONFIRM = "Take over";
export const TAKE_OVER_CANCEL = "Cancel";
export const UNRESERVED = "Others can't see that you're editing this cell. If someone changes it first, you'll choose which to keep.";
export const savingLine = (name) => `${nameOf(name)} is saving`;
export const focusedChangeLine = (columnName, name) => `${columnName || "This cell"} changed by ${nameOf(name)}`;
export const LIVE_OK = "Live";
export const LIVE_DOWN = "Live updates are off for now. Reconnecting…";
export const LIVE_STOPPED = "Live updates stopped. Reload the page to resume.";
export const LIVE_TIP = "Teammates' changes to NYA columns show here as they're saved";
export const LIVE_DOWN_TIP = "Teammates' changes show when you refresh. Your edits still save.";
export const TAKE_OVER_FAILED = "Couldn't take over this cell. Try again in a moment.";

// ------------------------------------------------------------------ lock state

/** One cell of one item: `<itemId>|nya:<columnId>` (the same key as `viewState.editKey`). */
export const cellKey = (itemId, key) => `${itemId}|${key}`;
/** The row key of an NYA column id. */
export const columnKey = (columnId) => `${NYA_PREFIX}${columnId}`;

function entry(lock, receivedAt) {
  if (!lock || lock.itemId == null || !lock.columnId) return null;
  const ttl = Number(lock.ttlMs);
  const key = columnKey(lock.columnId);
  return { ...lock, key, expiresAt: receivedAt + (Number.isFinite(ttl) && ttl > 0 ? ttl : 0) };
}

export const initialLocks = {};

/**
 * The locks shown on this tab's cells: cellKey -> {columnId, itemId, key, name, you, otherTab,
 * ttlMs, lockId, expiresAt}. Actions (`receivedAt` = when the event arrived, ms):
 * - `snapshot {locks, receivedAt}` (hello / `locks` event): replaces everything;
 * - `lock {lock, receivedAt}`: adds or renews one;
 * - `unlock {unlock}`: removes the cell's lock only when its `lockId` is the stored one (an
 *   older unlock never removes a newer lock);
 * - `prune {now}`: drops the expired ones.
 * Unchanged state keeps its identity.
 */
export function locksReducer(state, action) {
  const cur = state || initialLocks;
  switch (action?.type) {
    case "snapshot": {
      const next = {};
      for (const l of action.locks || []) {
        const e = entry(l, action.receivedAt);
        if (e) next[cellKey(e.itemId, e.key)] = e;
      }
      return next;
    }
    case "lock": {
      const e = entry(action.lock, action.receivedAt);
      if (!e) return cur;
      return { ...cur, [cellKey(e.itemId, e.key)]: e };
    }
    case "unlock": {
      const u = action.unlock;
      if (!u?.columnId) return cur;
      const k = cellKey(u.itemId, columnKey(u.columnId));
      const held = cur[k];
      if (!held || held.lockId !== u.lockId) return cur;
      const next = { ...cur };
      delete next[k];
      return next;
    }
    case "prune": {
      let next = cur;
      for (const [k, l] of Object.entries(cur)) {
        if (l.expiresAt > action.now) continue;
        if (next === cur) next = { ...cur };
        delete next[k];
      }
      return next;
    }
    default:
      return cur;
  }
}

/** The live lock on one cell, or null (none, or its time ran out). */
export function lockFor(locks, itemId, key, now) {
  const l = locks?.[cellKey(itemId, key)];
  return l && l.expiresAt > now ? l : null;
}

/**
 * The lock someone else (another person, my other tab, or a save on its way) holds on a grid
 * cell, or null. The tab's own lock (`you`) never blocks it; `context.claimed` (a ref:
 * cellKey -> until, ms) holds cells this tab just took over, until the stream's lock event says so.
 */
export function lockOnCell(context, itemId, key, now = Date.now()) {
  const k = cellKey(itemId, key);
  if (context?.claimed?.current?.[k] > now) return null;
  const l = lockFor(context?.locks, itemId, key, now);
  return l && !l.you ? l : null;
}

/** "active" under 10 s since the last input, "warning" from 10 to 30 s, "expired" from 30 s. */
export function idlePhase(lastInputAt, now) {
  const idle = now - lastInputAt;
  if (idle < LOCK_IDLE_WARN_MS) return "active";
  if (idle < LOCK_IDLE_MS) return "warning";
  return "expired";
}

/** Whole seconds until the idle save (20 at the start of the warning, 0 once expired). */
export const idleSecondsLeft = (lastInputAt, now) =>
  Math.max(0, Math.ceil((LOCK_IDLE_MS - (now - lastInputAt)) / 1000));

/**
 * What an acquire / take-over answer means (`status` 0 = network error or timeout):
 * held | refused | off | gone | bad_session | unreserved. A 404 is split by its body only:
 * the app's `{"error": ...}` (the item or view is gone) vs FastAPI's `{"detail": ...}` (the
 * route is missing: an older API during a deploy, treated like live updates being off).
 */
export function lockAnswerKind(status, body) {
  const code = body && typeof body === "object" ? body.error : undefined;
  const appBody = body && typeof body === "object" && "error" in body;
  if (status >= 200 && status < 300) return "held";
  if (status === 423) return "refused";
  if (status === 503 && code === "live_off") return "off";
  if (status === 404) return appBody ? "gone" : "off";
  if (status === 409 && appBody) return "gone";
  if (status === 403 && code === "column_not_in_view") return "gone";
  if (status === 400 && code === "bad_session") return "bad_session";
  return "unreserved";
}
