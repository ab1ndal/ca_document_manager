// The cell edit lock of this tab's one NYA editor (plan 2026-12-06-cell-lock-live-updates.md,
// Task 6): reserve the cell when an editor opens (nothing waits on it), keep the reservation with
// a heartbeat, save and free the cell after 30 s without input ("pause means the cell is open"),
// free it when the editor closes or the page goes away. A refused or lost reservation closes the
// editor and keeps the typed text as a held edit (Retry / Review). Users never see "lock",
// "lease" or "session": the words are in lib/cellLocks.js.
import { useCallback, useEffect, useRef, useState } from "react";
import {
  acquireCellLock,
  releaseCellLock,
  renewCellLock,
} from "@/lib/api";
import {
  IDLE_ANNOUNCE_AT,
  IDLE_CLOSED,
  IDLE_SAVED,
  IDLE_UNUSED,
  LOCK_HEARTBEAT_MS,
  LOCK_IDLE_MS,
  OTHER_TAB_TOAST,
  EDIT_HERE,
  TAKEN_OVER_BY_YOU,
  UNRESERVED,
  columnKey,
  countdownText,
  idlePhase,
  idleSecondsLeft,
  lockAnswerKind,
  lockFor,
  lockedToast,
  refusedToast,
  takenOverToast,
} from "@/lib/cellLocks";
import { sameInternalValue } from "@/lib/internalColumns";
import { classifySaveError } from "@/lib/internalEditing";
import { DEFAULT_KIND } from "@/lib/itemKinds";

/** The idle countdown is checked this often (it counts whole seconds). */
export const IDLE_CHECK_MS = 1000;
/** "Others can't see that you're editing" is said at most this often. */
export const UNRESERVED_TOAST_EVERY_MS = 5 * 60 * 1000;
/** Input inside these (when the editor's own element isn't known) counts as activity. */
const EDITOR_FALLBACK = ".ag-cell-edit-wrapper, .ag-popup-editor, .ag-root-wrapper, [data-nya-editor]";
const ACTIVITY = ["keydown", "input", "paste", "compositionupdate", "pointerdown", "wheel", "scroll"];

// ------------------------------------------------------------------ session id

export const SESSION_KEY = "nya.editSession";
export const SESSION_CHANNEL = "nya-edit-session";
const SESSION_RE = /^[A-Za-z0-9_-]{16,64}$/;

/** A new tab session id: 32 hex characters (matches the server's `^[A-Za-z0-9_-]{16,64}$`). */
export function newSessionId(cryptoImpl = globalThis.crypto) {
  if (cryptoImpl?.randomUUID) return cryptoImpl.randomUUID().replaceAll("-", "");
  const bytes = new Uint8Array(16);
  if (cryptoImpl?.getRandomValues) cryptoImpl.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function storageOf(storage) {
  if (storage !== undefined) return storage;
  try {
    return typeof sessionStorage !== "undefined" ? sessionStorage : null;
  } catch {
    return null;
  }
}

/** The tab's stored session id (kept across a reload), or a new one written there. */
export function readEditSession(storage) {
  const s = storageOf(storage);
  try {
    const kept = s?.getItem(SESSION_KEY);
    if (kept && SESSION_RE.test(kept)) return kept;
  } catch {
    // storage refused (private mode): a new id per load
  }
  const id = newSessionId();
  try {
    s?.setItem(SESSION_KEY, id);
  } catch {
    // ignored
  }
  return id;
}

const defaultChannel = (name) => (typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(name) : null);

/**
 * useEditSession({storage?, channel?}) -> [session, renew]. One id per tab, kept in
 * sessionStorage, so a reload still owns its cell. A duplicated tab copies sessionStorage: on
 * load the tab asks the other tabs (BroadcastChannel) and takes a new id when one answers with
 * the same. `renew()` takes a new id (after a `bad_session`) and returns it.
 */
export function useEditSession({ storage, channel = defaultChannel } = {}) {
  const [session, setSession] = useState(() => readEditSession(storage));
  const ref = useRef(session);
  const renew = useCallback(() => {
    const id = newSessionId();
    try {
      storageOf(storage)?.setItem(SESSION_KEY, id);
    } catch {
      // ignored
    }
    ref.current = id;
    setSession(id);
    return id;
  }, [storage]);

  useEffect(() => {
    let ch;
    try {
      ch = channel?.(SESSION_CHANNEL);
    } catch {
      ch = null;
    }
    if (!ch) return undefined;
    const onMessage = (e) => {
      const m = e?.data;
      if (!m || m.id !== ref.current) return;
      if (m.type === "ping") ch.postMessage({ type: "pong", id: m.id });
      else if (m.type === "pong") renew(); // another open tab has this id: we are the copy
    };
    ch.addEventListener?.("message", onMessage);
    try {
      ch.postMessage({ type: "ping", id: ref.current });
    } catch {
      // ignored
    }
    return () => {
      ch.removeEventListener?.("message", onMessage);
      try {
        ch.close?.();
      } catch {
        // ignored
      }
    };
  }, [channel, renew]);

  return [session, renew];
}

// ------------------------------------------------------------------ the lock hook

/** The editor's typed value and whether it differs from the value it opened with. */
function changedText(cur) {
  let value;
  try {
    value = cur.readEditorValue?.();
  } catch {
    value = undefined;
  }
  return { value, changed: value !== undefined && !sameInternalValue(value ?? null, cur.original ?? null) };
}

/** The same NYA cell of the same view. */
const sameCell = (a, b) => !!a && !!b && a.viewId === b.viewId && a.itemId === b.itemId && a.columnId === b.columnId;
const cellOf = (cur) => `${cur.viewId}|${cur.itemId}|${cur.columnId}`;

const answerOf = (e) => lockAnswerKind(Number.isFinite(e?.status) ? e.status : 0, e?.body ?? null);

/**
 * useCellLock({api, viewId, session, renewSession, liveStatus, locks, onHeld, onLost, onAnnounce,
 * onEditHere, toast, kind})
 *
 * - `begin({row, column, readEditorValue, cancelEditor, commitEditor, editorEl, original?, lockOn?})`:
 *   the editor is open; reserve its cell (4 s timeout, nothing waits). A second begin ends the
 *   first. `editorEl` = the editor's element (or a function returning it); input inside it
 *   (keys, selection, scroll, pointer) counts as activity. `lockOn: "input"` (the table): no
 *   reservation yet, nothing shown to others; `input(handle)` reserves at the first input, and
 *   a refusal then closes the editor without keeping the input (the cell says who edits).
 *   Returns the editor's handle.
 * - `input(handle)`: the first input in an editor begun with `lockOn: "input"` (later calls do
 *   nothing).
 * - `end(handle?)`: the editor closed. Frees the cell unless a save with the reservation is
 *   underway (`saveOptions`): its `onSettled` frees it when the save failed (the server frees
 *   it with a save that went through). Checks one microtask later, so the grid's order of
 *   "editing stopped" and "edit request" doesn't matter. With a handle, only that editor ends
 *   (an older editor's late completion never ends a newer one).
 * - `saveOptions(itemId, columnId)` -> {lease?, session, onSettled?}: what a save of this cell
 *   sends; `onSettled(saved)` = how the save ended (the save path calls it once).
 *
 * Releases and acquires of one cell run in order (an acquire waits for a release in flight),
 * and an obsolete answer never releases a lease the open editor of that cell shares (one
 * session holds one lease per cell).
 * - `handleUnlock(unlock)`: the live stream's `unlock` events (a take-over of our cell).
 * - `retryAllowed(itemId, key)`: false (and the locked toast) while someone else edits the cell.
 * - `editing`: null | {itemId, key, mode: acquiring | held | unlocked, phase, secondsLeft}.
 *
 * `onHeld(row, column, value, reason, by, byYou)`: keep typed text that couldn't be saved
 * (reason locked | taken_over | gone). `onLost({name, byYou, row, column})`: the cell was taken
 * over. `onAnnounce(text)`: the polite status line (countdown at 20 / 10 / 5 s, idle save).
 */
export function useCellLock({
  api,
  viewId,
  session,
  renewSession,
  liveStatus,
  locks,
  onHeld,
  onLost,
  onAnnounce,
  onEditHere,
  toast,
  kind = DEFAULT_KIND,
}) {
  const [editing, setEditing] = useState(null);
  const latest = useRef({});
  useEffect(() => {
    latest.current = { api, viewId, session, renewSession, locks, onHeld, onLost, onAnnounce, onEditHere, toast, kind };
  });
  const currentRef = useRef(null);
  // acquire -> startTimers -> beat -> acquire: the cycle goes through this ref
  const startRef = useRef(null);
  const offRef = useRef(false);
  const unreservedAtRef = useRef(-Infinity);
  // cell -> the release request in flight (an acquire of that cell waits for it)
  const releasesRef = useRef(new Map());

  // live updates came back: reserve cells again
  useEffect(() => {
    if (liveStatus === "live") offRef.current = false;
  }, [liveStatus]);

  const say = useCallback((text, tone, opts) => latest.current.toast?.(text, tone, opts), []);
  const announce = useCallback((text) => latest.current.onAnnounce?.(text), []);

  const show = useCallback((cur) => {
    if (currentRef.current !== cur) return;
    setEditing({ itemId: cur.itemId, key: cur.key, mode: cur.mode, phase: cur.phase, secondsLeft: cur.secondsLeft });
  }, []);

  const stopTimers = useCallback((cur) => {
    clearInterval(cur.heartbeat);
    clearInterval(cur.idle);
    cur.heartbeat = null;
    cur.idle = null;
    cur.unlisten?.();
    cur.unlisten = null;
  }, []);

  const release = useCallback((cur) => {
    if (!cur.lease || cur.released) return;
    cur.released = true;
    const open = currentRef.current;
    // the open editor of this cell holds (or is getting) the same lease: never free it
    if (open && open !== cur && !open.ended && sameCell(open, cur) && (!open.lease || open.lease === cur.lease)) return;
    const L = latest.current;
    const k = cellOf(cur);
    const pending = Promise.resolve(
      releaseCellLock(L.api, cur.viewId, { itemId: cur.itemId, columnId: cur.columnId, lease: cur.lease })
    )
      .catch(() => {})
      .finally(() => {
        if (releasesRef.current.get(k) === pending) releasesRef.current.delete(k);
      });
    releasesRef.current.set(k, pending);
  }, []);

  // Done with this editor: timers off, the cell freed unless a save with it is underway.
  const finish = useCallback(
    (cur, { free = true } = {}) => {
      cur.ended = true;
      clearTimeout(cur.unusedTimer);
      stopTimers(cur);
      if (free && !cur.saving) release(cur);
      if (currentRef.current === cur) {
        currentRef.current = null;
        setEditing(null);
      }
    },
    [release, stopTimers]
  );

  // Close the editor without saving; its typed text is kept as a held edit.
  const closeHolding = useCallback(
    (cur, reason, by, byYou) => {
      const { value, changed } = changedText(cur);
      cur.lease = null;
      finish(cur, { free: false });
      try {
        cur.cancelEditor?.();
      } catch {
        // ignored
      }
      if (changed) latest.current.onHeld?.(cur.row, cur.column, value, reason, by ?? null, !!byYou);
      return changed;
    },
    [finish]
  );

  // Close the editor without saving and without keeping what was typed (a refused first input).
  const closeDiscarding = useCallback(
    (cur) => {
      cur.lease = null;
      finish(cur, { free: false });
      try {
        cur.cancelEditor?.();
      } catch {
        // ignored
      }
      return false;
    },
    [finish]
  );

  const lost = useCallback(
    (cur, name, byYou) => {
      if (cur.lostDone || cur.ended) return;
      cur.lostDone = true;
      closeHolding(cur, "taken_over", name, byYou);
      say(byYou ? TAKEN_OVER_BY_YOU : takenOverToast(name), "warning");
      latest.current.onLost?.({ name: name ?? null, byYou: !!byYou, row: cur.row, column: cur.column });
    },
    [closeHolding, say]
  );

  const unreserved = useCallback(() => {
    const now = Date.now();
    if (now - unreservedAtRef.current < UNRESERVED_TOAST_EVERY_MS) return;
    unreservedAtRef.current = now;
    say(UNRESERVED, "info");
  }, [say]);

  // Save after a pause (or after 15 min without a save): the server frees the cell with the save.
  const autosave = useCallback(
    (cur) => {
      if (cur.ended || cur.idleDone) return;
      cur.idleDone = true;
      stopTimers(cur);
      const { changed } = changedText(cur);
      if (!changed) release(cur);
      try {
        cur.commitEditor?.();
      } catch {
        // ignored
      }
      announce(changed ? IDLE_SAVED : IDLE_CLOSED);
    },
    [announce, release, stopTimers]
  );

  const idleCheck = useCallback(
    (cur) => {
      if (cur.ended || currentRef.current !== cur) return;
      const now = Date.now();
      const phase = idlePhase(cur.lastInputAt, now);
      if (phase === "expired") {
        autosave(cur);
        return;
      }
      const secondsLeft = phase === "warning" ? idleSecondsLeft(cur.lastInputAt, now) : null;
      if (phase === "warning") {
        const due = IDLE_ANNOUNCE_AT.filter((t) => secondsLeft <= t && !cur.announced.has(t));
        if (due.length) {
          for (const t of due) cur.announced.add(t);
          announce(countdownText(secondsLeft));
        }
      }
      if (phase !== cur.phase || secondsLeft !== cur.secondsLeft) {
        cur.phase = phase;
        cur.secondsLeft = secondsLeft;
        show(cur);
      }
    },
    [announce, autosave, show]
  );

  const listen = useCallback(
    (cur) => {
      if (typeof document === "undefined") return;
      const editorEl = () => {
        try {
          return typeof cur.editorEl === "function" ? cur.editorEl() : cur.editorEl;
        } catch {
          return null;
        }
      };
      const inside = (node) => {
        if (!node || node.nodeType === undefined) return false;
        const el = editorEl();
        if (el) return el === node || !!el.contains?.(node);
        const elem = node.nodeType === 1 ? node : node.parentElement;
        return !!elem?.closest?.(EDITOR_FALLBACK);
      };
      const active = () => {
        cur.lastInputAt = Date.now();
        cur.announced.clear();
        if (cur.phase !== "active") idleCheck(cur);
      };
      const onActivity = (e) => {
        if (inside(e.target)) active();
      };
      const onSelection = () => {
        if (inside(document.activeElement)) active();
      };
      for (const type of ACTIVITY) document.addEventListener(type, onActivity, true);
      document.addEventListener("selectionchange", onSelection, true);
      cur.unlisten = () => {
        for (const type of ACTIVITY) document.removeEventListener(type, onActivity, true);
        document.removeEventListener("selectionchange", onSelection, true);
      };
    },
    [idleCheck]
  );

  const reserved = useCallback(
    (cur, res) => {
      cur.lease = res?.lease ?? null;
      cur.lockId = res?.lockId ?? null;
      cur.released = false;
      cur.mode = "held";
      show(cur);
    },
    [show]
  );

  // One reservation attempt -> the answer kind. `quiet`: a re-reservation after the lease ran out
  // (a deploy, a slow tab): only a refusal is shown, as a lost cell.
  const acquire = useCallback(
    async function attempt(cur, { quiet = false, retried = false, session } = {}) {
      const L = latest.current;
      let res;
      let kindOf;
      let err = null;
      const releasing = releasesRef.current.get(cellOf(cur));
      if (releasing) await releasing; // this cell's release first, then the new reservation
      if (cur.ended || currentRef.current !== cur) return "ended";
      try {
        res = await acquireCellLock(L.api, cur.viewId, { itemId: cur.itemId, columnId: cur.columnId, session: session ?? L.session });
        kindOf = "held";
      } catch (e) {
        err = e;
        kindOf = answerOf(e);
      }
      if (cur.ended || currentRef.current !== cur) {
        // the editor closed meanwhile (or another opened): never keep the cell, unless its save
        // waits for this answer (`whenLocked`): it goes with the lease, the server frees it
        if (kindOf === "held" && res?.lease) {
          cur.lease = res.lease;
          cur.released = false;
          if (!cur.saveWaiting) release(cur);
        } else if (kindOf === "refused" && cur.saveWaiting) {
          // the waiting save is dropped (the first input is discarded): say who edits
          const name = err?.holder ?? err?.body?.name ?? null;
          say(err?.otherTab ?? err?.body?.otherTab ? OTHER_TAB_TOAST : lockedToast(name), "info");
        }
        return kindOf;
      }
      switch (kindOf) {
        case "held":
          reserved(cur, res);
          if (!cur.heartbeat) startRef.current?.(cur);
          break;
        case "refused": {
          const name = err?.holder ?? err?.body?.name ?? null;
          const otherTab = !!(err?.otherTab ?? err?.body?.otherTab);
          if (quiet) {
            lost(cur, name, otherTab);
            break;
          }
          // a reservation asked at the first input: the input is discarded, the editor closes
          const changed = cur.onInput ? closeDiscarding(cur) : closeHolding(cur, "locked", name, false);
          if (otherTab) {
            const row = cur.row;
            const column = cur.column;
            const editHere = latest.current.onEditHere;
            say(OTHER_TAB_TOAST, "info", editHere ? { action: { label: EDIT_HERE, onClick: () => editHere(row, column) } } : undefined);
          } else {
            say(changed ? refusedToast(name) : lockedToast(name), changed ? "warning" : "info");
          }
          break;
        }
        case "off":
          offRef.current = true;
          cur.mode = "unlocked";
          stopTimers(cur);
          show(cur);
          break;
        case "gone": {
          if (quiet) {
            cur.mode = "unlocked";
            stopTimers(cur);
            show(cur);
            break;
          }
          const words = classifySaveError(err, cur.column, cur.row, latest.current.kind);
          closeHolding(cur, "gone", null, false);
          say(words.toast, "warning");
          break;
        }
        case "bad_session":
          if (!retried) {
            const fresh = latest.current.renewSession?.();
            return attempt(cur, { quiet, retried: true, session: fresh || undefined });
          }
          cur.mode = "unlocked";
          show(cur);
          break;
        default:
          // unreserved: the save still goes (the version check guards it)
          if (quiet) {
            cur.wantLock = true; // try again on the next heartbeat
            break;
          }
          cur.mode = "unlocked";
          stopTimers(cur);
          show(cur);
          unreserved();
      }
      return kindOf;
    },
    [closeDiscarding, closeHolding, lost, release, reserved, say, show, stopTimers, unreserved]
  );

  const beat = useCallback(
    async (cur) => {
      if (cur.ended || currentRef.current !== cur || cur.beating) return;
      if (idlePhase(cur.lastInputAt, Date.now()) === "expired") return;
      cur.beating = true;
      try {
        if (!cur.lease) {
          if (cur.wantLock) {
            cur.wantLock = false;
            await acquire(cur, { quiet: true });
          }
          return;
        }
        const L = latest.current;
        try {
          await renewCellLock(L.api, cur.viewId, { itemId: cur.itemId, columnId: cur.columnId, lease: cur.lease });
        } catch (e) {
          if (cur.ended || currentRef.current !== cur) return;
          if (e?.status !== 410) return; // network / 5xx (a deploy): keep editing, try the next beat
          const reason = e.body?.reason;
          if (reason === "taken_over") {
            lost(cur, e.body?.name ?? null, false);
          } else if (reason === "max_hold") {
            autosave(cur);
          } else {
            // expired (a slow tab, a deploy): reserve again quietly; only a refusal is a loss
            cur.lease = null;
            cur.released = true;
            await acquire(cur, { quiet: true });
          }
        }
      } finally {
        cur.beating = false;
      }
    },
    [acquire, autosave, lost]
  );

  // the heartbeat, the idle countdown and the activity listeners of a reserved editor
  const startTimers = useCallback(
    (cur) => {
      cur.heartbeat = setInterval(() => void beat(cur), LOCK_HEARTBEAT_MS);
      cur.idle = setInterval(() => idleCheck(cur), IDLE_CHECK_MS);
      listen(cur);
    },
    [beat, idleCheck, listen]
  );
  useEffect(() => {
    startRef.current = startTimers;
  }, [startTimers]);

  const begin = useCallback(
    ({ row, column, readEditorValue, cancelEditor, commitEditor, editorEl, original, lockOn } = {}) => {
      const prev = currentRef.current;
      if (prev && !prev.ended) finish(prev);
      if (!row?.id || !column) return null;
      const columnId = column.id ?? String(column.key || "").slice(4);
      const cur = {
        row,
        column,
        itemId: row.id,
        columnId,
        key: column.key ?? columnKey(columnId),
        viewId: latest.current.viewId,
        original: original !== undefined ? original : row[column.key ?? columnKey(columnId)] ?? null,
        readEditorValue,
        cancelEditor,
        commitEditor,
        editorEl,
        lease: null,
        lockId: null,
        mode: "acquiring",
        phase: "active",
        secondsLeft: null,
        lastInputAt: Date.now(),
        announced: new Set(),
        saving: false,
        ended: false,
        // the table reserves at the first input, not when the editor opens
        onInput: lockOn === "input",
        waiting: lockOn === "input",
      };
      currentRef.current = cur;
      if (offRef.current || !cur.viewId) {
        cur.mode = "unlocked"; // live updates are off: no reservation, nothing said
        cur.waiting = false;
        show(cur);
        return cur;
      }
      if (cur.waiting) {
        // nothing reserved or shown until the first input; an editor nobody types in closes
        // unsaved after the idle time, so it never keeps an old base version open for long
        cur.unusedTimer = setTimeout(() => {
          if (cur.ended || !cur.waiting || currentRef.current !== cur) return;
          finish(cur);
          try {
            cur.cancelEditor?.();
          } catch {
            // ignored
          }
          announce(IDLE_UNUSED);
        }, LOCK_IDLE_MS);
        return cur;
      }
      show(cur);
      void acquire(cur);
      return cur;
    },
    [acquire, announce, finish, show]
  );

  const input = useCallback(
    (handle) => {
      const cur = currentRef.current;
      if (!cur || cur.ended || !cur.waiting || (handle && handle !== cur)) return;
      cur.waiting = false;
      clearTimeout(cur.unusedTimer);
      cur.lastInputAt = Date.now();
      show(cur);
      cur.lockPending = acquire(cur).then((kind) => {
        cur.lockPending = null;
        return kind;
      });
    },
    [acquire, show]
  );

  // The editor of this cell while its first input's reservation is on its way, else null.
  const pendingCell = useCallback((itemId, columnId) => {
    const cur = currentRef.current;
    const matches = cur && cur.itemId === itemId && (cur.columnId === columnId || cur.key === columnId);
    return matches && cur.lockPending ? cur : null;
  }, []);
  // The commit barrier (keys): the in-flight reservation (-> its answer kind), or null.
  const lockPending = useCallback((itemId, columnId) => pendingCell(itemId, columnId)?.lockPending ?? null, [pendingCell]);

  const end = useCallback(
    async (handle) => {
      const cur = currentRef.current;
      if (!cur || (handle && handle !== cur)) return; // an older editor: the newer one stays
      await Promise.resolve(); // an edit request right after (or before) us has marked the save
      if (currentRef.current !== cur || cur.ended) return;
      finish(cur);
    },
    [finish]
  );

  // What a save of this editor's cell sends (its lease, the tab session, how it ended).
  const optionsFor = useCallback(
    (cur) => {
      const session = latest.current.session;
      cur.saving = true; // the server frees the cell with this save
      const lease = cur.lease;
      let settled = false;
      const onSettled = (saved) => {
        if (settled) return;
        settled = true;
        cur.saving = false;
        if (saved && lease && cur.lease === lease) {
          cur.released = true; // the save freed it on the server
          cur.lease = null;
        } else if (!saved && cur.ended) {
          release(cur); // a refused or failed save keeps the reservation: free it now
        }
      };
      return lease ? { lease, session, onSettled } : session ? { session, onSettled } : { onSettled };
    },
    [release]
  );

  const saveOptions = useCallback(
    (itemId, columnId) => {
      const session = latest.current.session;
      const cur = currentRef.current;
      const matches = cur && cur.itemId === itemId && (cur.columnId === columnId || cur.key === columnId);
      if (!matches) return session ? { session } : {};
      return optionsFor(cur);
    },
    [optionsFor]
  );

  // The commit barrier (saves): a save of a cell whose first input's reservation is on its way
  // waits for the answer -> {kind, options}: "refused" = drop the save (the input is discarded;
  // the toast says who edits), else save with `options` (the lease when held). Null when no
  // reservation is on its way (save at once with `saveOptions`).
  const whenLocked = useCallback(
    (itemId, columnId) => {
      const cur = pendingCell(itemId, columnId);
      if (!cur) return null;
      cur.saveWaiting = true;
      return cur.lockPending.then((kind) => {
        cur.saveWaiting = false;
        return kind === "refused" ? { kind } : { kind, options: optionsFor(cur) };
      });
    },
    [optionsFor, pendingCell]
  );

  const handleUnlock = useCallback(
    (u) => {
      const cur = currentRef.current;
      if (!cur || cur.ended || !cur.lockId || u?.lockId !== cur.lockId) return;
      if (u.reason === "taken_over") lost(cur, u.by ?? null, !!u.byYou);
    },
    [lost]
  );

  const retryAllowed = useCallback(
    (itemId, key) => {
      const l = lockFor(latest.current.locks, itemId, key, Date.now());
      if (!l || l.you) return true;
      say(l.otherTab ? OTHER_TAB_TOAST : lockedToast(l.name), "info");
      return false;
    },
    [say]
  );

  // Leaving: free the cell (best effort; the 20 s lease and the server's sweep are the
  // guarantee). Back from the back-forward cache with the editor open: reserve it again.
  useEffect(() => {
    if (typeof window === "undefined") return undefined;
    const onHide = () => {
      const cur = currentRef.current;
      if (!cur || cur.ended || !cur.lease) return;
      release(cur);
      cur.lease = null;
    };
    const onShow = (e) => {
      const cur = currentRef.current;
      if (!e?.persisted || !cur || cur.ended) return;
      cur.lastInputAt = Date.now();
      if (offRef.current || cur.waiting) return; // no input yet: nothing to reserve again
      cur.mode = "acquiring";
      show(cur);
      void acquire(cur);
    };
    window.addEventListener("pagehide", onHide);
    window.addEventListener("pageshow", onShow);
    return () => {
      window.removeEventListener("pagehide", onHide);
      window.removeEventListener("pageshow", onShow);
    };
  }, [acquire, release, show]);

  // Unmount (page switch): free the cell.
  useEffect(
    () => () => {
      const cur = currentRef.current;
      if (cur && !cur.ended) finish(cur);
    },
    [finish]
  );

  return { begin, input, end, lockPending, whenLocked, saveOptions, handleUnlock, retryAllowed, editing };
}
