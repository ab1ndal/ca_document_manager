// The live stream of the open view (plan 2026-12-06-cell-lock-live-updates.md, Task 6): one
// stream per (tab session, project, view), shared by the table and the detail panel. Teammates'
// NYA values go to the view reducer (`live/cells`), the cell locks are kept here, and the hook
// says whether the stream covers the loaded rows (`coveredSince`), so useView can adopt a moved
// NYA stamp without a reload. Times compared here are the server's own (cursor, read times);
// lock expiry is a TTL counted from receipt, so the browser clock is never compared with them.
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { openLiveStream } from "@/lib/liveStream";
import { liveUrl } from "@/lib/api";
import { cellKey, columnKey, initialLocks, locksReducer } from "@/lib/cellLocks";
import { initialPresence, presenceReducer } from "@/lib/presence";

/** Locks are pruned (expired TTLs dropped) this often. */
export const LOCK_PRUNE_MS = 2000;
/** `columns` frames come in bursts (a preset adds several): one column reload after the last. */
export const COLUMNS_DEBOUNCE_MS = 2000;
/** A `resync` reload waits a random 0-10 s, so a wave of tabs never reloads at once. */
export const RESYNC_MAX_DELAY_MS = 10000;
/** A saved value announced by its `unlock` but not here yet: one quiet reload after this. */
export const SAVED_GUARD_MS = 5000;

const BUCKETS = ["items", "review", "rejected"];
const at = (iso) => {
  const t = typeof iso === "string" ? Date.parse(iso) : NaN;
  return Number.isFinite(t) ? t : null;
};
/** a <= b for two server times (ISO text); false when either is unreadable. */
const notAfter = (a, b) => {
  const x = at(a);
  const y = at(b);
  return x != null && y != null && x <= y;
};

/** Whether the item is in the loaded rows. */
export function rowIn(data, itemId) {
  if (!data) return false;
  return BUCKETS.some((b) => (data[b] || []).some((r) => r.id === itemId));
}

/** The stored version of one NYA cell in the loaded rows (0 when none). */
export function versionIn(data, itemId, key) {
  if (!data) return 0;
  for (const b of BUCKETS) {
    for (const r of data[b] || []) {
      if (r.id === itemId) return r._internal?.[key] ?? 0;
    }
  }
  return 0;
}

/**
 * Whether the stream covers rows read at `readAt` -> `readAt` or null. `run` = the stream's
 * coverage: `start` (server time from which every change reached this tab) while `valid`; after
 * a gap (`valid` false) the next rows load read after `liveFrom` (and not the one shown when the
 * gap began, `gapReadAt`) starts coverage again.
 */
export function coverageOf(run, readAt) {
  if (!run || !readAt) return null;
  if (run.valid) return run.start && notAfter(run.start, readAt) ? readAt : null;
  if (run.restart && readAt !== run.gapReadAt && run.liveFrom && notAfter(run.liveFrom, readAt)) return readAt;
  return null;
}

const NO_RUN = { valid: false, start: null, restart: false, gapReadAt: null, liveFrom: null };

/**
 * useLiveView({api, projectId, viewId, session, dispatch, readAt, rowsLoaded, data, onColumns,
 * onResync, onReload, onUnlock, onBadSession, getToken?, openStream?, random?})
 *
 * - Opens the view's stream once its rows have an `internalReadAt`; the first connect sends
 *   `since = readAt`, so writes between the rows read and the subscribe are replayed. A view
 *   without NYA columns (no read time) opens it once its server rows are loaded (`rowsLoaded`),
 *   presence-only, without `since`. Reopens on a project / view change, closes on unmount.
 * - `presence` -> the others' positions (`lib/presence`); every `hello` clears them (a snapshot
 *   follows when anyone is there) and bumps `helloSeq`, so the tab re-sends its own position.
 * - `cells` -> dispatch `live/cells`; `hello` / `locks` -> lock snapshot; `lock` / `unlock` ->
 *   the lock state (pruned every 2 s); `unlock` also goes to `onUnlock` (the cell lock hook).
 * - `unlock{reason: "saved", version}` before that version reached the rows: the cell shows as
 *   saving by the holder (a lock entry with `saving: true`) until it does; after 5 s, one
 *   `onReload()` and the mark goes.
 * - `columns` -> `onColumns()` once, 2 s after the last; `resync` -> `onResync()` after a random
 *   0-10 s. Both end the coverage until the next rows load; that load's `readAt` becomes the
 *   stream's cursor.
 * - `onBadSession()` -> the new session id (the stream reads `session` per attempt).
 *
 * Returns {status, statusAt, locks, coveredSince, covered, presence, helloSeq}: `status` = idle (no stream) |
 * connecting | live | reconnecting | hidden | off | stopped; `covered` = {columns: Set of column
 * ids, columnsStamp} of the last `hello` / `columns` frame.
 */
export function useLiveView({
  api,
  projectId,
  viewId,
  session,
  dispatch,
  readAt,
  rowsLoaded = false,
  data,
  onColumns,
  onResync,
  onReload,
  onUnlock,
  onBadSession,
  getToken,
  openStream = openLiveStream,
  random = Math.random,
}) {
  const [status, setStatus] = useState("idle");
  const [statusAt, setStatusAt] = useState(null);
  const [locks, locksDispatch] = useReducer(locksReducer, initialLocks);
  const [presence, presenceDispatch] = useReducer(presenceReducer, initialPresence);
  const [helloSeq, setHelloSeq] = useState(0);
  const [covered, setCovered] = useState(null);
  const [run, setRun] = useState(NO_RUN);
  const [guards, setGuards] = useState({});
  // a hello announced a catch-up (`coveredFrom`): no coverage until its `cells` frame is in
  const [catchingUp, setCatchingUp] = useState(false);
  const pendingFrom = useRef(null);

  // the latest props for the stream's callbacks (the stream itself outlives renders)
  const latest = useRef({});
  useEffect(() => {
    latest.current = { dispatch, onColumns, onResync, onReload, onUnlock, onBadSession, session, readAt, data, locks, getToken };
  });

  const streamRef = useRef(null);
  const timers = useRef({ columns: null, resync: null, guards: new Map() });
  // after a gap, the next rows load's read time becomes the stream's cursor
  const cursorFromLoad = useRef(false);

  // Opened once per (project, view) as soon as rows with a read time are there (or, in a view
  // without NYA columns, its server rows: presence only).
  const streamKey = projectId && viewId ? `${projectId}|${viewId}` : null;
  const [readyKey, setReadyKey] = useState(null);
  if (streamKey && (readAt || rowsLoaded) && readyKey !== streamKey) setReadyKey(streamKey);
  const ready = !!streamKey && readyKey === streamKey;

  const invalidate = useCallback(() => {
    const cur = streamRef.current?.cursor?.() ?? null;
    setRun({ valid: false, start: null, restart: true, gapReadAt: latest.current.readAt ?? null, liveFrom: cur });
    cursorFromLoad.current = true;
  }, []);

  useEffect(() => {
    if (!ready) return undefined;
    const t = timers.current;
    const ctrl = new AbortController();
    const view = viewId;

    const onEvent = ({ type, data: d }) => {
      const L = latest.current;
      const now = Date.now();
      switch (type) {
        case "hello": {
          locksDispatch({ type: "snapshot", locks: d?.locks || [], receivedAt: now });
          presenceDispatch({ type: "clear" });
          setHelloSeq((n) => n + 1);
          setCovered({ columns: new Set(d?.columns || []), columnsStamp: d?.columnsStamp ?? null });
          const from = d?.coveredFrom ?? null;
          pendingFrom.current = from;
          setCatchingUp(from != null);
          if (from == null) {
            // no catch-up (no cursor, or too old): coverage starts again with the next load
            setRun({ valid: false, start: null, restart: true, gapReadAt: L.readAt ?? null, liveFrom: d?.now ?? null });
          }
          break;
        }
        case "cells": {
          if (Array.isArray(d?.cells) && d.cells.length) {
            L.dispatch?.({ type: "live/cells", cells: d.cells, at: now, view });
          }
          const from = pendingFrom.current;
          if (from != null) {
            // the catch-up from our cursor is in: a run that covered the rows before the drop goes on
            pendingFrom.current = null;
            setCatchingUp(false);
            setRun((prev) => {
              if (coverageOf(prev, L.readAt)) return prev.valid ? prev : { ...NO_RUN, valid: true, start: L.readAt };
              return { ...NO_RUN, valid: true, start: from };
            });
          }
          break;
        }
        case "lock":
          locksDispatch({ type: "lock", lock: d, receivedAt: now });
          break;
        case "locks":
          locksDispatch({ type: "snapshot", locks: d?.locks || [], receivedAt: now });
          break;
        case "unlock": {
          if (d?.reason === "saved" && Number.isFinite(d.version) && d.columnId) {
            const key = columnKey(d.columnId);
            const k = cellKey(d.itemId, key);
            const held = L.locks?.[k];
            // our own save settles through its answer; a teammate's waits for its cells frame
            // (only for a loaded row: an item this list does not show never reloads it)
            if (!held?.you && rowIn(L.data, d.itemId) && versionIn(L.data, d.itemId, key) < d.version) {
              setGuards((g) => ({
                ...g,
                [k]: {
                  columnId: d.columnId, itemId: d.itemId, key, name: held?.name ?? null, you: !!held?.you,
                  otherTab: !!held?.otherTab, lockId: d.lockId, version: d.version, saving: true,
                  expiresAt: now + SAVED_GUARD_MS,
                },
              }));
              clearTimeout(t.guards.get(k));
              t.guards.set(k, setTimeout(() => {
                t.guards.delete(k);
                const cur = latest.current.data;
                const still = rowIn(cur, d.itemId) && versionIn(cur, d.itemId, key) < d.version;
                setGuards((g) => {
                  if (!(k in g)) return g;
                  const next = { ...g };
                  delete next[k];
                  return next;
                });
                if (still) latest.current.onReload?.();
              }, SAVED_GUARD_MS));
            }
          }
          locksDispatch({ type: "unlock", unlock: d });
          L.onUnlock?.(d);
          break;
        }
        case "columns":
          setCovered({ columns: new Set(d?.columns || []), columnsStamp: d?.columnsStamp ?? null });
          invalidate();
          clearTimeout(t.columns);
          t.columns = setTimeout(() => {
            t.columns = null;
            latest.current.onColumns?.();
          }, COLUMNS_DEBOUNCE_MS);
          break;
        case "resync":
          invalidate();
          if (!t.resync) {
            t.resync = setTimeout(() => {
              t.resync = null;
              latest.current.onResync?.();
            }, Math.round(random() * RESYNC_MAX_DELAY_MS));
          }
          break;
        case "presence":
          presenceDispatch({ type: "event", data: d });
          break;
        default:
          break; // tick / bye: the reader keeps the cursor and reconnects
      }
    };

    const onStatus = (s) => {
      setStatus(s);
      setStatusAt(Date.now());
    };

    const handle = openStream({
      url: () => liveUrl(api, view, latest.current.session),
      getToken: (...args) => (latest.current.getToken || api.getToken)(...args),
      onEvent,
      onStatus,
      onBadSession: () => latest.current.onBadSession?.(),
      since: latest.current.readAt ?? null,
      signal: ctrl.signal,
    });
    streamRef.current = handle;
    const prune = setInterval(() => locksDispatch({ type: "prune", now: Date.now() }), LOCK_PRUNE_MS);

    return () => {
      ctrl.abort();
      handle?.close?.();
      if (streamRef.current === handle) streamRef.current = null;
      clearInterval(prune);
      clearTimeout(t.columns);
      clearTimeout(t.resync);
      for (const g of t.guards.values()) clearTimeout(g);
      t.columns = null;
      t.resync = null;
      t.guards.clear();
      cursorFromLoad.current = false;
      pendingFrom.current = null;
      setCatchingUp(false);
      locksDispatch({ type: "snapshot", locks: [], receivedAt: 0 });
      presenceDispatch({ type: "clear" });
      setGuards({});
      setCovered(null);
      setRun(NO_RUN);
      setStatus("idle");
      setStatusAt(null);
    };
  }, [api, ready, viewId, openStream, random, invalidate]);

  // After a gap (resync / columns), the reload's read time is where a reconnect catches up from.
  useEffect(() => {
    if (!readAt || !cursorFromLoad.current) return;
    const handle = streamRef.current;
    if (!handle) return;
    if (readAt === run.gapReadAt) return; // not the reload yet
    cursorFromLoad.current = false;
    handle.setCursor?.(readAt);
  }, [readAt, run.gapReadAt]);

  const coveredSince = status === "live" && !catchingUp ? coverageOf(run, readAt) : null;

  // locks plus the "saving" marks whose value hasn't reached the rows yet
  const shown = useMemo(() => {
    const open = Object.entries(guards).filter(([, g]) => versionIn(data, g.itemId, g.key) < g.version);
    if (!open.length) return locks;
    const next = { ...locks };
    for (const [k, g] of open) if (!next[k]) next[k] = g;
    return next;
  }, [locks, guards, data]);

  return { status, statusAt, locks: shown, coveredSince, covered, presence, helloSeq };
}
