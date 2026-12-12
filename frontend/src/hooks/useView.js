import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { DEFAULT_KIND, kindParam, kindUi, normalizeKind, numberLabel } from "@/lib/itemKinds";
import { viewReducer, initialViewState } from "@/lib/viewState";
import { saveView, readView } from "@/lib/viewCache";
import {
  ApiError,
  ConflictError,
  TimeoutError,
  isAbortError,
  setInternalValue,
  internalValuesFor,
  dismissSuggestions as dismissSuggestionsApi,
  viewPath,
} from "@/lib/api";
import { sameInternalValue, validateInternal } from "@/lib/internalColumns";
import { dismissValue } from "@/lib/autofill";
import { classifySaveError } from "@/lib/internalEditing";
import { rowsRequestUrl } from "@/lib/views";
import { DEFAULT_GROUP } from "@/lib/viewGroups";
import { parseServerTiming, reportViewLoad, trackViewLoad } from "@/lib/telemetry";

// Responsiveness rule: nothing the UI waits on may block for long.
export const VIEW_TIMEOUT_MS = 8000;
// A view load that timed out once is asked again, quietly, with this budget: the server keeps
// building a big group the first try started (e.g. a closed group right after a deploy), so
// the second try usually finds it ready. Only a second timeout is shown as an error.
export const VIEW_RETRY_TIMEOUT_MS = 30000;
export const DECISION_TIMEOUT_MS = 8000;
export const REFRESH_TIMEOUT_MS = 15000;
// Refresh again on window focus / tab visible when the last one is older than this.
export const FOCUS_REFRESH_AFTER_MS = 30000;
// A view load (group / view / search switch) refreshes only when the last refresh is older than
// this: the server would answer from its debounce anyway, so the request would be wasted.
export const LOAD_REFRESH_AFTER_MS = 90000;
// Show "what is happening" text for anything slower than this.
export const SLOW_AFTER_MS = 1000;

const isOfflineError = (e) => e instanceof ApiError && (e.status === 0 || e.status === 503);

const optimisticBucket = (decision) =>
  decision === "accepted" ? "items" : decision === "rejected" ? "rejected" : undefined;

/**
 * View loading, decisions, seen markers and the background ACC refresh.
 *
 * - load(view, q, fieldKeys, group): aborts the previous load; shows the cached copy at once on
 *   a view or group switch (cached per group); first load = skeleton, later loads keep rows (loading=true -> thin bar);
 *   on success caches the response and fires a background refresh.
 * - refresh(): POST views/refresh; changed > 0 -> silent reload. Failures only update
 *   `refreshInfo` (shown in SyncStatus), never the main error state.
 * - decide(row, decision): optimistic, settled by the server's {row, bucket}. A saved Accept /
 *   Reject is confirmed by a toast with Undo (= decide(row, null), as the Accepted / Rejected
 *   lists do).
 *
 * `api` is the project-scoped api (`api.forProject(id)`); `projectId` keys the cached copies.
 * `kind` (default RFIs): the document kind of the page; its refresh and sync go to that kind's
 * sync (`?kind=`; RFIs: today's URLs) and its toasts use its words.
 * `view` is a saved view's id: rows come from /views/{id}/rows, decisions and seen markers go
 * to /views/{id}/....
 */
export function useView(api, { projectId, onToast, kind = DEFAULT_KIND } = {}) {
  const ui = kindUi(kind);
  // RFIs: today's request (no parameter); another kind names itself
  const kindQs = normalizeKind(kind) === DEFAULT_KIND ? "" : `?${kindParam(kind)}`;
  const [state, dispatch] = useReducer(viewReducer, initialViewState);
  const [slow, setSlow] = useState(false);
  // the first try timed out and the quiet retry runs (shown as "Preparing …")
  const [preparing, setPreparing] = useState(false);
  const [refreshInfo, setRefreshInfo] = useState({ checking: false, result: null, at: null });

  const stateRef = useRef(state);
  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  const toastRef = useRef(onToast);
  useEffect(() => {
    toastRef.current = onToast;
  }, [onToast]);
  // `opts.action` = {label, onClick, ariaLabel?}: a button on the toast (e.g. Undo).
  const toast = useCallback((msg, kind, opts) => toastRef.current?.(msg, kind, opts), []);

  const reqIdRef = useRef(0);
  const loadCtrlRef = useRef(null);
  const slowTimerRef = useRef(null);
  // {view, q, fieldKeys, group} of the latest load: every reload (refresh, retry, conflict)
  // repeats it as it was asked.
  const argsRef = useRef(null);
  const refreshPromiseRef = useRef(null);
  const lastRefreshAtRef = useRef(0);
  const mountedRef = useRef(true);
  // internalStamp: one quiet reload for an unknown stamp, per view / group.
  const stampReloadedRef = useRef(false);
  const ownWriteRef = useRef(false);
  // the live stream's coverage of the loaded rows ({coveredSince, covered}, from useLiveView)
  const liveRef = useRef(null);
  const setLiveCoverage = useCallback((live) => {
    liveRef.current = live || null;
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      loadCtrlRef.current?.abort();
      clearTimeout(slowTimerRef.current);
    };
  }, []);

  // ------------------------------------------------------------------ load

  const fetchView = useCallback(
    async (args, { silent = false, afterLoad } = {}) => {
      const { view, q, group } = args;
      const groupChanged = (argsRef.current?.group ?? null) !== (group ?? null);
      loadCtrlRef.current?.abort();
      const ctrl = new AbortController();
      loadCtrlRef.current = ctrl;
      const reqId = ++reqIdRef.current;
      if (argsRef.current?.view !== view || groupChanged) stampReloadedRef.current = false;
      argsRef.current = args;

      // Telemetry (not for silent reloads): the load's time, the final attempt's Server-Timing,
      // whether the cached copy showed first. Reported once, never for an aborted or superseded load.
      const t0 = performance.now();
      const timing = { answered: false, cachedFirst: false, retried: false, server: {} };
      const endTrack = silent ? null : trackViewLoad();
      const onResponse = (res) => {
        timing.server = parseServerTiming(res?.headers?.get?.("server-timing") ?? null);
      };
      const report = (outcome) => {
        if (silent) return;
        reportViewLoad({
          projectId,
          ms: performance.now() - t0,
          serverMs: timing.server.view,
          totalMs: timing.server.total,
          outcome,
          retried: timing.retried,
          cachedFirst: timing.cachedFirst,
          group: group ?? DEFAULT_GROUP,
        });
      };

      dispatch({ type: "load/start", reqId, view, silent, reset: groupChanged });
      if (!stateRef.current.data || stateRef.current.view !== view || groupChanged) {
        // Shown as soon as it is read, unless a newer load started or the server answered first
        // (the reducer ignores it then: another reqId, or data already there).
        readView(projectId, view, q, group).then((cached) => {
          if (cached && reqIdRef.current === reqId) {
            if (!timing.answered) timing.cachedFirst = true;
            dispatch({ type: "load/cached", reqId, data: cached });
          }
        });
      }

      clearTimeout(slowTimerRef.current);
      setPreparing(false);
      if (!silent) {
        setSlow(false);
        slowTimerRef.current = setTimeout(() => {
          if (reqIdRef.current === reqId) setSlow(true);
        }, SLOW_AFTER_MS);
      }

      try {
        const url = rowsRequestUrl(args);
        let data;
        try {
          data = await api.get(url, { timeoutMs: VIEW_TIMEOUT_MS, signal: ctrl.signal, onResponse });
        } catch (first) {
          // Only a timeout of the current load is retried; an abort (a newer load, leaving the
          // page) or any other error goes straight to the handling below.
          if (!(first instanceof TimeoutError) || ctrl.signal.aborted || reqIdRef.current !== reqId) {
            throw first;
          }
          if (!silent) setPreparing(true);
          timing.retried = true;
          timing.server = {};
          data = await api.get(url, { timeoutMs: VIEW_RETRY_TIMEOUT_MS, signal: ctrl.signal, onResponse });
        }
        timing.answered = true;
        if (reqIdRef.current !== reqId) return;
        report("ok");
        dispatch({ type: "load/success", reqId, data, same: sameInternalValue });
        void saveView(projectId, view, q, data, group);
        afterLoad?.();
      } catch (e) {
        timing.answered = true;
        if (isAbortError(e) || reqIdRef.current !== reqId) return;
        report(e instanceof TimeoutError ? "timeout" : isOfflineError(e) ? "offline" : "error");
        if (isOfflineError(e)) {
          const cached = await readView(projectId, view, q, group);
          if (reqIdRef.current !== reqId) return;
          if (cached) {
            dispatch({ type: "load/success", reqId, data: cached, fromCache: true, error: e });
            return;
          }
        }
        if (silent && stateRef.current.data && !stateRef.current.fromCache) {
          // A background reload failing must not replace good rows with an error.
          dispatch({ type: "load/success", reqId, data: stateRef.current.data });
          return;
        }
        dispatch({ type: "load/failure", reqId, error: e });
      } finally {
        endTrack?.();
        if (reqIdRef.current === reqId) {
          clearTimeout(slowTimerRef.current);
          setSlow(false);
          setPreparing(false);
          if (loadCtrlRef.current === ctrl) loadCtrlRef.current = null;
        }
      }
    },
    [api, projectId]
  );

  const refresh = useCallback(() => {
    if (refreshPromiseRef.current) return refreshPromiseRef.current;
    lastRefreshAtRef.current = Date.now();
    setRefreshInfo((r) => ({ ...r, checking: true }));
    const p = (async () => {
      let result;
      try {
        result = await api.post(`/views/refresh${kindQs}`, undefined, { timeoutMs: REFRESH_TIMEOUT_MS });
      } catch (e) {
        result = {
          done: false,
          changed: 0,
          syncedAt: null,
          error: e instanceof TimeoutError ? "timeout" : e?.body?.error || (e?.status === 0 ? "offline" : "unavailable"),
        };
      }
      lastRefreshAtRef.current = Date.now();
      if (!mountedRef.current) return result;
      setRefreshInfo({ checking: false, result, at: new Date().toISOString() });
      // `changed` is only a yes/no signal: reload the current view without a loading state.
      const loadedStamp = stateRef.current.data?.internalStamp ?? null;
      const asksNya = (argsRef.current?.fieldKeys || []).some((k) => String(k).startsWith("nya:"));
      // Teammates' NYA edits: an opaque stamp, compared only for equality; an unknown stamp
      // (older server, cached copy, our own write) reloads once, never on every refresh.
      const unknown = loadedStamp == null || ownWriteRef.current;
      let stampMoved =
        asksNya && !stateRef.current.fromCache &&
        (unknown ? !stampReloadedRef.current : result?.internalStamp != null && result.internalStamp !== loadedStamp);
      if (
        asksNya && !stateRef.current.fromCache && loadedStamp != null && result?.internalStamp != null &&
        result.internalStamp !== loadedStamp &&
        liveCovers(liveRef.current, stateRef.current.data, argsRef.current?.fieldKeys, result)
      ) {
        // the live stream already brought every NYA change since these rows were read
        dispatch({ type: "live/stamp", stamp: result.internalStamp });
        ownWriteRef.current = false;
        stampMoved = false;
      }
      if (stampMoved) {
        stampReloadedRef.current = true;
        ownWriteRef.current = false;
      }
      if (result && (Number(result.changed) > 0 || stampMoved) && argsRef.current) {
        fetchView(argsRef.current, { silent: true });
      } else if (stateRef.current.fromCache && argsRef.current && !result?.error) {
        // We were showing a cached copy but the server answers again: reload properly.
        fetchView(argsRef.current, { silent: true });
      }
      return result;
    })().finally(() => {
      refreshPromiseRef.current = null;
    });
    refreshPromiseRef.current = p;
    return p;
  }, [api, fetchView, kindQs]);

  const refreshIfStale = useCallback(() => {
    if (refreshPromiseRef.current) return refreshPromiseRef.current;
    if (Date.now() - lastRefreshAtRef.current < LOAD_REFRESH_AFTER_MS) return undefined;
    return refresh();
  }, [refresh]);

  const load = useCallback(
    (view, q = "", fieldKeys = [], group = null) =>
      fetchView({ view, q, fieldKeys, group }, { afterLoad: refreshIfStale }),
    [fetchView, refreshIfStale]
  );

  /** Reload the open view quietly (live updates: a resync, a column change, a missing value). */
  const reload = useCallback(() => {
    if (argsRef.current) return fetchView(argsRef.current, { silent: true });
    return undefined;
  }, [fetchView]);

  const retry = useCallback(() => {
    if (argsRef.current) return fetchView(argsRef.current, { afterLoad: refresh });
  }, [fetchView, refresh]);

  // Near-real-time: check ACC again when the user comes back to the tab.
  useEffect(() => {
    const onFocus = () => {
      if (document.visibilityState === "hidden" || !argsRef.current) return;
      if (Date.now() - lastRefreshAtRef.current <= FOCUS_REFRESH_AFTER_MS) return;
      const s = stateRef.current;
      if (s.error && !s.loading) retry();
      else refresh();
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [refresh, retry]);

  // ------------------------------------------------------------------ decisions

  const decideRef = useRef(null);

  // Undo from the confirmation toast: only the decision the toast acknowledged (same
  // decisionVersion), in the view it was decided in.
  const undoDecision = useCallback(
    (view, settled) => {
      const s = stateRef.current;
      if (s.view !== view) {
        toast("Go back to that view to undo — its Accepted / Rejected list has Undo.", "info");
        return;
      }
      const current = ["items", "review", "rejected"]
        .flatMap((b) => s.data?.[b] || [])
        .find((r) => r.id === settled.id);
      // Undo only the decision this toast acknowledged: if someone decided again since (a reload
      // brought a newer version), leave their decision alone and say so.
      if (current && (current.decisionVersion ?? null) !== (settled.decisionVersion ?? null)) {
        toast(`This ${ui.countOne}'s decision changed since; nothing was undone.`, "info");
        return;
      }
      decideRef.current?.(current || settled, null);
    },
    [toast, ui]
  );

  const decide = useCallback(
    async (row, decision) => {
      const s = stateRef.current;
      if (!s.data || !s.view || s.pending[row.id]) return;
      const viewGen = s.viewGen;
      const view = s.view;
      const original = row;
      const originalBucket = ["items", "review", "rejected"].find((b) =>
        (s.data[b] || []).some((r) => r.id === row.id)
      );

      dispatch({ type: "decide/optimistic", rfiId: row.id, decision, bucket: optimisticBucket(decision), viewGen });
      try {
        const res = await api.post(
          `${viewPath(view)}/decisions`,
          {
            rfiId: row.id,
            decision,
            expectedVersion: row.decisionVersion ?? null,
            signature: row.signature ?? "",
          },
          { timeoutMs: DECISION_TIMEOUT_MS }
        );
        dispatch({ type: "decide/settled", rfiId: row.id, row: res?.row ?? null, bucket: res?.row ? res.bucket : null, viewGen, people: res?.internalPeople });
        if (!res?.row) {
          toast(`This ${ui.countOne} no longer belongs in this view — removed from the list.`, "info");
          return;
        }
        // a review round row decides its whole RFI: named by its number, with every round
        const rounds = Number.isInteger(row.roundCount) && row.roundCount > 1 && row.rfiId != null ? row.roundCount : 0;
        const number = rounds ? row[ui.numberKey] || ui.noNumber : numberLabel(row, ui);
        const ident = number ? `${ui.noun} ${number}` : `The ${ui.countOne}`;
        const all = rounds ? ` (all ${rounds} review rounds)` : "";
        if (decision) {
          const said = decision === "accepted" ? `${ident} accepted${all}.` : `${ident} rejected for everyone${all}.`;
          toast(said, "success", {
            action: {
              label: "Undo",
              ariaLabel: `Undo: ${said}`,
              onClick: () => undoDecision(view, res.row),
            },
          });
        } else {
          toast(`Decision undone for ${ident}${all}.`, "info");
        }
      } catch (e) {
        if (e instanceof ConflictError) {
          // The 409 carries the current row and its bucket: settle it directly. Older servers
          // without a bucket: replace in place, then reload quietly.
          const bucket = e.row ? (e.bucket ?? undefined) : null;
          dispatch({ type: "decide/settled", rfiId: row.id, row: e.row, bucket, viewGen, people: e.body?.internalPeople });
          toast(`This ${ui.countOne} changed — please re-check`, "warning");
          if (bucket === undefined && argsRef.current && stateRef.current.view === view) {
            fetchView(argsRef.current, { silent: true });
          }
          return;
        }
        // Roll back just this row (other decisions or a reload may have happened meanwhile).
        dispatch({ type: "decide/settled", rfiId: row.id, row: original, bucket: originalBucket ?? null, viewGen });
        toast(
          e instanceof TimeoutError
            ? `Saving the decision for ${numberLabel(row, ui) || `this ${ui.countOne}`} timed out — please try again.`
            : `Couldn't save the decision for ${numberLabel(row, ui) || `this ${ui.countOne}`} — please try again.`,
          "error"
        );
      }
    },
    [api, fetchView, toast, undoDecision, ui]
  );
  useEffect(() => {
    decideRef.current = decide;
  }, [decide]);

  // ------------------------------------------------------------------ NYA cells

  const retryRef = useRef(null);
  const savesRef = useRef(new Map()); // cell -> promise of its latest save (resolves, never rejects)
  const latestAttemptRef = useRef(new Map()); // cell -> newest save attempt
  const attemptRef = useRef(0);
  const cacheTimerRef = useRef(null);
  useEffect(() => () => clearTimeout(cacheTimerRef.current), []);
  // Write the patched rows through to the cached copy (debounced, last write wins), so reopening
  // the view never flashes the old value or sends an old version.
  const writeThrough = useCallback(
    (view) => {
      clearTimeout(cacheTimerRef.current);
      cacheTimerRef.current = setTimeout(() => {
        const st = stateRef.current;
        const args = argsRef.current;
        if (st.view === view && st.data && !st.fromCache && args?.view === view) {
          void saveView(projectId, view, args.q, st.data, args.group);
        }
      }, 500);
    },
    [projectId]
  );
  /**
   * Save one NYA cell. `column` = the NYA column definition; `opts.baseVersion` = the version the
   * caller's editor started from (detail panel; `null` = no stored cell). The base is the editor's,
   * never a newer table version a refresh brought in meanwhile (that would skip the conflict
   * check): an explicit `baseVersion` wins, else the passed row (read when the grid editor
   * opened), else the live row. A newer version is adopted only by "Use mine" (retryInternal).
   * Pending edits stay in `edits` until the server settles them, whatever reloads happen.
   * Returns the server's answer, or null when not saved.
   */
  const setInternal = useCallback(
    async (row, column, raw, opts = {}) => {
      const { onArchived, lease, session, onSettled, allowInactive, onPersonRefused } = opts;
      const s = stateRef.current;
      if (!s.view || !row?.id || !column?.key) {
        onSettled?.(false);
        return null;
      }
      const checked = validateInternal(column, raw);
      if (!checked.ok) {
        onSettled?.(false);
        toast(checked.message, "error");
        return null;
      }
      const key = column.key;
      const viewGen = s.viewGen;
      const view = s.view;
      const live = ["items", "review", "rejected"].flatMap((b) => s.data?.[b] || []).find((r) => r.id === row.id) || row;
      const own = row._internal && key in row._internal;
      const from = own ? row : live;
      const explicit = opts.baseVersion !== undefined;
      const base = explicit ? opts.baseVersion
        : from._internal && key in from._internal ? from._internal[key] : null;
      const baseValue = "baseValue" in opts ? opts.baseValue : from[key];
      // Saves on one cell run one after the other: each is tagged, so an older answer never
      // settles or removes a newer edit, and a queued save builds on our own saved version.
      const cell = `${row.id}|${key}`;
      const attempt = ++attemptRef.current;
      latestAttemptRef.current.set(cell, attempt);
      dispatch({
        type: "internal/optimistic", rfiId: row.id, key, value: checked.value, viewGen, attempt,
        base: { value: baseValue ?? null, version: base ?? null },
      });
      const prev = savesRef.current.get(cell);
      let release;
      const mine = new Promise((r) => {
        release = r;
      });
      savesRef.current.set(cell, mine);
      let outcome = null;
      try {
        const prior = prev ? await prev : null;
        const expected = prior?.saved ? prior.version : base ?? null;
        const res = await setInternalValue(
          api,
          view,
          { rfiId: row.id, columnId: column.id ?? key.slice(4), value: checked.value, expectedVersion: expected, lease, session, allowInactive },
          { timeoutMs: DECISION_TIMEOUT_MS }
        );
        ownWriteRef.current = true;
        stampReloadedRef.current = false;
        outcome = { saved: true, version: res?.version ?? null };
        dispatch({ type: "internal/settled", rfiId: row.id, key, attempt, result: { value: checked.value, ...(res || {}) }, viewGen });
        writeThrough(view);
        return res ?? {};
      } catch (e) {
        const { kind, toast: said } = classifySaveError(e, column, live, ui.kind);
        if (latestAttemptRef.current.get(cell) !== attempt) {
          // a newer edit of this cell is queued and decides what is shown; no toast for this one
          if (kind === "conflict") outcome = { conflict: true };
          return null;
        }
        if (kind === "conflict") {
          const b = e.body || {};
          dispatch({
            type: "internal/conflict", rfiId: row.id, key, viewGen, attempt,
            current: { value: b.value ?? null, version: b.version ?? null, updatedAt: b.updatedAt ?? null, updatedBy: b.updatedBy ?? null },
            people: b.internalPeople,
          });
          toast(said, "warning");
          writeThrough(view);
        } else if (kind === "locked") {
          // someone else is editing the cell: the text is kept (Retry once they finish)
          dispatch({
            type: "internal/held", rfiId: row.id, key, value: checked.value, viewGen,
            reason: "locked", by: e?.holder ?? e?.body?.name ?? null, byYou: false,
          });
          toast(said, "warning");
        } else if (kind === "archived") {
          dispatch({ type: "internal/conflict", rfiId: row.id, key, viewGen, attempt, current: null, reason: "column_archived" });
          toast(said, "warning");
          onArchived?.();
        } else {
          dispatch({ type: "internal/failed", rfiId: row.id, key, viewGen, attempt, reason: kind });
          const action = kind === "failed"
            ? { label: "Retry", ariaLabel: `Retry: ${said}`, onClick: () => retryRef.current?.(row.id, column) }
            : undefined;
          toast(said, "error", action ? { action } : undefined);
          if (kind === "person") onPersonRefused?.(); // someone was marked inactive meanwhile: read the people again
          if (kind === "not_in_view" && argsRef.current && stateRef.current.view === view) {
            fetchView(argsRef.current, { silent: true });
          }
        }
        return null;
      } finally {
        try {
          onSettled?.(!!outcome?.saved); // the cell lock hook frees a reservation a failed save kept
        } catch {
          // a listener's error never breaks the save queue
        }
        release(outcome);
        if (savesRef.current.get(cell) === mine) savesRef.current.delete(cell);
        if (latestAttemptRef.current.get(cell) === attempt) latestAttemptRef.current.delete(cell);
      }
    },
    [api, fetchView, toast, writeThrough, ui]
  );

  /** Resolves once every NYA cell save in flight (and any queued behind it) has settled. */
  const waitForSaves = useCallback(async () => {
    while (savesRef.current.size) {
      await Promise.all([...savesRef.current.values()]);
    }
  }, []);

  /** Re-send a failed or conflicting edit ("Use mine" sends it against their version). */
  const retryInternal = useCallback(
    (rfiId, column, opts) => {
      const s = stateRef.current;
      const edit = s.edits[`${rfiId}|${column.key}`];
      if (!edit) return null;
      const row = ["items", "review", "rejected"].flatMap((b) => s.data?.[b] || []).find((r) => r.id === rfiId) || { id: rfiId };
      return setInternal(row, column, edit.value, { baseVersion: edit.theirs?.version ?? edit.base?.version ?? null, ...opts });
    },
    [setInternal]
  );
  useEffect(() => {
    retryRef.current = retryInternal;
  }, [retryInternal]);

  // A cut Notes cell: read the whole text (one PK read) into the row before an editor opens, so
  // the 200-character preview is never saved back. -> true when the row now holds the full text.
  const loadFullInternal = useCallback(
    async (rfiId, key) => {
      const s = stateRef.current;
      if (!s.view || !rfiId || !key) return false;
      const viewGen = s.viewGen;
      try {
        const res = await internalValuesFor(api, s.view, rfiId, { timeoutMs: DECISION_TIMEOUT_MS });
        const f = (res?.fields || []).find((x) => x?.key === key);
        if (!f) return false;
        dispatch({ type: "internal/full", rfiId, key, value: f.value ?? null, version: f.version ?? null, viewGen, people: res?.internalPeople });
        return stateRef.current.viewGen === viewGen;
      } catch {
        return false;
      }
    },
    [api]
  );
  /**
   * Dismiss auto-fill suggestions (`row._suggest[key]` items) of one cell: stored by the
   * server, then dropped from the row. Throws the server's error (the caller says it).
   */
  const dismissSuggestions = useCallback(
    async (row, column, items) => {
      const view = stateRef.current.view;
      const values = (items || []).map(dismissValue);
      if (!view || !row?.id || !column?.key || !values.length) return;
      await dismissSuggestionsApi(api, view, { rfiId: row.id, columnId: column.id ?? column.key.slice(4), values });
      dispatch({ type: "suggest/dismissed", rfiId: row.id, key: column.key, values });
    },
    [api]
  );
  const expireFlash = useCallback((k) => dispatch({ type: "flash/expire", k }), []);
  const discardInternal = useCallback((rfiId, key) => dispatch({ type: "internal/discard", rfiId, key }), []);
  /** Person labels read elsewhere (a detail read, the people list): merged into the open view's map. */
  const mergePeople = useCallback((people) => {
    if (people && typeof people === "object") dispatch({ type: "people/merge", people, view: stateRef.current.view });
  }, []);
  /**
   * Keep an editor's typed text that couldn't be saved (someone else edits the cell, took it
   * over, or it left the view): an unsaved edit with Retry / Review (`reason` locked |
   * taken_over | gone, `by` their name, `byYou` = this user's other tab).
   */
  const holdInternal = useCallback((row, column, value, reason, by = null, byYou = false) => {
    if (!row?.id || !column?.key) return;
    dispatch({ type: "internal/held", rfiId: row.id, key: column.key, value, reason, by, byYou, viewGen: stateRef.current.viewGen });
  }, []);

  // ------------------------------------------------------------------ seen / sync

  const undoingSeenRef = useRef(false);

  // Undo of "mark all seen": the server puts the mark back only if it is still the one this
  // toast acknowledged (`mark` = the stored cutoff and the previous mark it answered with).
  // The New / Updated flags come back from a silent reload, never guessed locally. The Undo
  // goes to the view that was marked, even after switching views; only a view still open is
  // reloaded (another one shows its flags when it is next opened).
  const undoSeen = useCallback(
    async (view, mark) => {
      if (undoingSeenRef.current) return; // a second click while the first runs
      undoingSeenRef.current = true;
      try {
        await api.post(`${viewPath(view)}/seen/undo`, { cutoff: mark.cutoff, previous: mark.previous },
          { timeoutMs: DECISION_TIMEOUT_MS });
        const open = stateRef.current.view === view;
        if (argsRef.current && open) fetchView(argsRef.current, { silent: true });
        toast(open ? "New and updated flags are back." : "Undone: the New and updated flags are back in that view.", "info");
      } catch (e) {
        if (e instanceof ConflictError && e.body?.error === "seen_moved") {
          toast("Already marked seen again since — nothing undone.", "info");
        } else {
          toast("Couldn't undo — please try again.", "error");
        }
      } finally {
        undoingSeenRef.current = false;
      }
    },
    [api, fetchView, toast]
  );

  const markSeen = useCallback(async () => {
    const s = stateRef.current;
    const cutoff = s.data?.generatedAt;
    if (!s.view || !cutoff || s.fromCache) return;
    const view = s.view;
    dispatch({ type: "seen/success", cutoff });
    let res;
    try {
      res = await api.post(`${viewPath(view)}/seen`, { cutoff }, { timeoutMs: DECISION_TIMEOUT_MS });
    } catch {
      toast(`Couldn't mark ${ui.countMany} as seen — they may show as New again.`, "error");
      if (argsRef.current && stateRef.current.view === view) fetchView(argsRef.current, { silent: true });
      return;
    }
    // Undo only when this call really moved the mark (an older server sends no `undoable`)
    if (res?.undoable === true && typeof res.cutoff === "string" && "previous" in res) {
      const mark = { cutoff: res.cutoff, previous: res.previous ?? null };
      toast("Marked all as seen.", "success", {
        action: { label: "Undo", ariaLabel: "Undo mark all seen", onClick: () => undoSeen(view, mark) },
      });
    }
  }, [api, fetchView, toast, undoSeen, ui]);

  const syncNow = useCallback(
    async (mode = "incremental") => {
      try {
        const res = await api.post(`/sync${kindQs}`, { mode }, { timeoutMs: DECISION_TIMEOUT_MS });
        toast(
          res?.started
            ? mode === "full" ? "Full sync started." : "Sync started."
            : res?.recent
              ? "Checked ACC less than 2 minutes ago; showing the latest."
              : "A sync is already running.",
          "info"
        );
      } catch (e) {
        toast(e instanceof TimeoutError ? "Sync request timed out." : "Couldn't start a sync.", "error");
        return;
      }
      // Joins the running sync (up to ~12 s) and reloads the view if anything changed.
      if (mode !== "full") refresh();
    },
    [api, refresh, toast, kindQs]
  );

  return {
    data: state.data,
    view: state.view,
    loading: state.loading,
    slow,
    preparing,
    error: state.error,
    fromCache: state.fromCache,
    pending: state.pending,
    edits: state.edits,
    lastChange: state.lastChange,
    // teammates' values that just arrived: "<id>|nya:<col>" -> arrival time (the cell's mark)
    flash: state.flash,
    expireFlash,
    refreshInfo,
    load,
    retry,
    refresh,
    decide,
    setInternal,
    retryInternal,
    dismissSuggestions,
    waitForSaves,
    discardInternal,
    holdInternal,
    loadFullInternal,
    mergePeople,
    // the project's people stamp of the last refresh answer (null: older server); a change means
    // a name, initials or status moved: reload the people list and re-resolve labels
    peopleStamp: refreshInfo.result?.peopleStamp ?? null,
    markSeen,
    syncNow,
    // live updates (useLiveView): the reducer's dispatch, the rows' read time and coverage
    dispatch,
    readAt: state.data?.internalReadAt ?? null,
    setLiveCoverage,
    reloadQuietly: reload,
  };
}

/**
 * Whether the live stream covers every NYA change since the loaded rows were read (council
 * C2): it has been live since their read time, the column definitions are the ones the rows
 * were built with (and the refresh answer's, when it says), and every NYA column asked for is
 * one the stream sends.
 */
export function liveCovers(live, data, fieldKeys, result) {
  if (!live || !data?.internalReadAt || live.coveredSince !== data.internalReadAt) return false;
  const stamp = live.covered?.columnsStamp;
  if (stamp == null || stamp !== data.internalColumnsStamp) return false;
  if (result?.internalColumnsStamp != null && result.internalColumnsStamp !== stamp) return false;
  const columns = live.covered?.columns;
  if (!columns) return false;
  return (fieldKeys || [])
    .map(String)
    .filter((k) => k.startsWith("nya:"))
    .every((k) => columns.has(k.slice(4)));
}
