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
};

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
    default:
      return state;
  }
}
