const BUCKETS = ["items", "review", "rejected"];

export const initialViewState = {
  view: null,
  viewGen: 0,
  reqId: 0,
  loading: false,
  data: null,
  // true while `data` came from the local cache (last good response), not the server
  fromCache: false,
  // last load error (Error) or null; kept alongside cached data for the offline banner
  error: null,
  // rfiId -> true while a decision request is in flight
  pending: {},
  // NYA cell edits not settled yet, kept beside the rows so reloads never lose them:
  // "<rfiId>|<key>" -> {rfiId, key, value, status: "saving"|"failed"|"conflict", base, theirs?, reason?}
  edits: {},
  // "<rfiId>|<key>" -> {updatedAt, updatedBy} of this tab's last saved write (tooltips)
  lastChange: {},
};

export const editKey = (rfiId, key) => `${rfiId}|${key}`;

function withoutKey(obj, k) {
  if (!(k in obj)) return obj;
  const next = { ...obj };
  delete next[k];
  return next;
}

/** Set an NYA value (and its version) on one row of every bucket; other rows keep their identity. */
function patchInternal(data, rfiId, key, value, version, { clearEarlier = false } = {}) {
  const next = { ...data };
  for (const b of BUCKETS) {
    const rows = data[b] || [];
    if (!rows.some((r) => r.id === rfiId)) continue;
    next[b] = rows.map((r) => {
      if (r.id !== rfiId) return r;
      const row = { ...r, _internal: { ...(r._internal || {}), [key]: version } };
      if (value === null || value === undefined) delete row[key];
      else row[key] = value;
      if (Array.isArray(r._internalTrunc) && r._internalTrunc.includes(key)) {
        row._internalTrunc = r._internalTrunc.filter((k) => k !== key);
      }
      if (clearEarlier && Array.isArray(r._earlierRound)) row._earlierRound = r._earlierRound.filter((k) => k !== key);
      return row;
    });
  }
  return next;
}

/** A failed edit whose value the server now holds was saved after all: drop it. */
function dropSavedFailures(edits, data, same) {
  let next = edits;
  for (const [k, e] of Object.entries(edits)) {
    if (e.status !== "failed") continue;
    const row = BUCKETS.flatMap((b) => data?.[b] || []).find((r) => r.id === e.rfiId);
    if (row && same(row[e.key] ?? null, e.value ?? null)) next = withoutKey(next, k);
  }
  return next;
}

function withCounts(data) {
  const all = BUCKETS.flatMap((b) => data[b] || []);
  return {
    ...data,
    counts: {
      ...(data.counts || {}),
      items: (data.items || []).length,
      review: (data.review || []).length,
      rejected: (data.rejected || []).length,
      new: all.filter((r) => r.newState === "new").length,
      updated: all.filter((r) => r.newState === "updated").length,
    },
  };
}

function mapRows(data, fn) {
  const next = { ...data };
  for (const b of BUCKETS) next[b] = (data[b] || []).map(fn);
  return next;
}

const cid = (r) => String(r?.customIdentifier ?? "");

// Server order is customIdentifier descending; keep it when inserting a moved row.
function insertSorted(rows, row) {
  if (!cid(row)) return [row, ...rows];
  const i = rows.findIndex((r) => cid(r) < cid(row));
  return i === -1 ? [...rows, row] : [...rows.slice(0, i), row, ...rows.slice(i)];
}

function findBucket(data, id) {
  return BUCKETS.find((b) => (data[b] || []).some((r) => r.id === id));
}

function withoutPending(pending, id) {
  if (!id || !pending[id]) return pending;
  const next = { ...pending };
  delete next[id];
  return next;
}

/**
 * Put `row` (id `id`) where the server says it belongs.
 * - row null or bucket null: no longer visible in this view -> removed from every bucket.
 * - bucket "items"|"review"|"rejected": moved there.
 * - bucket undefined (e.g. a 409 conflict carries only the row): replaced in place.
 */
function placeRow(data, id, row, bucket) {
  const next = {};
  if (row == null || bucket === null) {
    for (const b of BUCKETS) next[b] = (data[b] || []).filter((r) => r.id !== id);
  } else if (BUCKETS.includes(bucket)) {
    for (const b of BUCKETS) next[b] = (data[b] || []).filter((r) => r.id !== id);
    next[bucket] = insertSorted(next[bucket], row);
  } else {
    for (const b of BUCKETS) next[b] = (data[b] || []).map((r) => (r.id === id ? row : r));
  }
  return withCounts({ ...data, ...next });
}

/** An answer for an older save attempt than the edit now held for that cell. */
function isStale(edit, action) {
  return !!edit && action.attempt != null && edit.attempt != null && edit.attempt !== action.attempt;
}

export function viewReducer(state, action) {
  switch (action.type) {
    case "load/start": {
      // `reset`: the same view asked for another group: its rows are another list.
      const changed = action.view !== state.view || !!action.reset;
      return {
        ...state,
        view: action.view,
        viewGen: changed ? state.viewGen + 1 : state.viewGen,
        reqId: action.reqId,
        // silent reloads (after a background refresh found changes) keep the UI as is
        loading: action.silent && !changed ? state.loading : true,
        data: changed ? null : state.data,
        pending: changed ? {} : state.pending,
        edits: changed ? {} : state.edits,
        lastChange: changed ? {} : state.lastChange,
      };
    }
    case "load/cached":
      // Show the last good response for this view at once while the server load runs.
      if (action.reqId !== state.reqId || state.data) return state;
      return { ...state, data: action.data, fromCache: true };
    case "load/success":
      if (action.reqId !== state.reqId) return state;
      return {
        ...state,
        loading: false,
        data: action.data,
        fromCache: !!action.fromCache,
        error: action.error ?? null,
        edits: action.same ? dropSavedFailures(state.edits, action.data, action.same) : state.edits,
      };
    case "load/failure":
      if (action.reqId !== state.reqId) return state;
      return { ...state, loading: false, error: action.error ?? null };
    case "decide/optimistic": {
      if (action.viewGen !== state.viewGen || !state.data) return state;
      const pending = { ...state.pending, [action.rfiId]: true };
      const current = findBucket(state.data, action.rfiId);
      if (!current) return { ...state, pending };
      const old = state.data[current].find((r) => r.id === action.rfiId);
      const row = { ...old, decision: action.decision, decisionStale: false };
      // `bucket` (optional): where the row is expected to land, so it moves at once.
      const data = action.bucket
        ? placeRow(state.data, action.rfiId, row, action.bucket)
        : mapRows(state.data, (r) => (r.id === action.rfiId ? row : r));
      return { ...state, data, pending };
    }
    case "decide/settled": {
      if (action.viewGen !== state.viewGen || !state.data) return state;
      const id = action.row?.id ?? action.rfiId;
      const pending = withoutPending(state.pending, id);
      if (id == null) return { ...state, pending };
      return { ...state, data: placeRow(state.data, id, action.row ?? null, action.bucket), pending };
    }
    case "decide/failed":
      if (action.viewGen !== state.viewGen) return state;
      return { ...state, data: action.snapshot, pending: withoutPending(state.pending, action.rfiId) };
    case "seen/success": {
      if (!state.data) return state;
      const gen = state.data.generatedAt;
      if (gen && new Date(action.cutoff).getTime() < new Date(gen).getTime()) return state;
      const data = mapRows(state.data, (r) => (r.newState ? { ...r, newState: null } : r));
      return { ...state, data: withCounts(data) };
    }
    case "internal/optimistic": {
      if (action.viewGen !== state.viewGen) return state;
      const k = editKey(action.rfiId, action.key);
      // `attempt` tags this save: an older save's answer never settles or removes a newer edit.
      const edit = { rfiId: action.rfiId, key: action.key, value: action.value, status: "saving", base: action.base, attempt: action.attempt };
      return { ...state, edits: { ...state.edits, [k]: edit } };
    }
    case "internal/settled": {
      if (action.viewGen !== state.viewGen) return state;
      const k = editKey(action.rfiId, action.key);
      const { value, version, updatedAt, updatedBy } = action.result || {};
      const data = state.data ? patchInternal(state.data, action.rfiId, action.key, value ?? null, version ?? null, { clearEarlier: true }) : state.data;
      if (isStale(state.edits[k], action)) {
        // an older save landed: the row shows the stored value, the newer edit stays pending
        return { ...state, data, lastChange: { ...state.lastChange, [k]: { updatedAt: updatedAt ?? null, updatedBy: updatedBy ?? null } } };
      }
      return {
        ...state,
        data,
        edits: withoutKey(state.edits, k),
        lastChange: { ...state.lastChange, [k]: { updatedAt: updatedAt ?? null, updatedBy: updatedBy ?? null } },
      };
    }
    case "internal/conflict": {
      // Their value lands in the row; mine is kept (a 10,000-character note is never thrown away).
      if (action.viewGen !== state.viewGen) return state;
      const k = editKey(action.rfiId, action.key);
      const mine = state.edits[k];
      if (isStale(mine, action)) return state;
      const cur = action.current;
      const data = cur && state.data ? patchInternal(state.data, action.rfiId, action.key, cur.value ?? null, cur.version ?? null) : state.data;
      const edit = {
        ...(mine || { rfiId: action.rfiId, key: action.key, value: action.value, base: null }),
        status: "conflict",
        theirs: cur || null,
        reason: action.reason ?? null,
      };
      return { ...state, data, edits: { ...state.edits, [k]: edit } };
    }
    case "internal/failed": {
      if (action.viewGen !== state.viewGen) return state;
      const k = editKey(action.rfiId, action.key);
      const mine = state.edits[k];
      if (!mine || isStale(mine, action)) return state;
      return { ...state, edits: { ...state.edits, [k]: { ...mine, status: "failed", reason: action.reason ?? null } } };
    }
    case "internal/full": {
      // The whole text of a cut Notes cell, read before editing it (the preview is never saved).
      if (action.viewGen !== state.viewGen || !state.data) return state;
      return { ...state, data: patchInternal(state.data, action.rfiId, action.key, action.value ?? null, action.version ?? null) };
    }
    case "internal/discard":
      return { ...state, edits: withoutKey(state.edits, editKey(action.rfiId, action.key)) };
    default:
      return state;
  }
}
