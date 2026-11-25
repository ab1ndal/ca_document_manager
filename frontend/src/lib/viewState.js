const BUCKETS = ["items", "review", "rejected"];

export const initialViewState = {
  view: null,
  viewGen: 0,
  reqId: 0,
  loading: false,
  data: null,
};

const ts = (row) => {
  const t = new Date(row?.updatedAt ?? row?.createdAt ?? 0).getTime();
  return Number.isNaN(t) ? 0 : t;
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

export function viewReducer(state, action) {
  switch (action.type) {
    case "load/start": {
      const changed = action.view !== state.view;
      return {
        ...state,
        view: action.view,
        viewGen: changed ? state.viewGen + 1 : state.viewGen,
        reqId: action.reqId,
        loading: true,
        data: changed ? null : state.data,
      };
    }
    case "load/success":
      if (action.reqId !== state.reqId) return state;
      return { ...state, loading: false, data: action.data };
    case "load/failure":
      if (action.reqId !== state.reqId) return state;
      return { ...state, loading: false };
    case "decide/optimistic": {
      if (action.viewGen !== state.viewGen || !state.data) return state;
      const data = mapRows(state.data, (r) =>
        r.id === action.rfiId ? { ...r, decision: action.decision, decisionStale: false } : r
      );
      return { ...state, data };
    }
    case "decide/settled": {
      if (action.viewGen !== state.viewGen || !state.data) return state;
      const id = action.row.id;
      const next = {};
      for (const b of BUCKETS) next[b] = (state.data[b] || []).filter((r) => r.id !== id);
      if (BUCKETS.includes(action.bucket)) next[action.bucket] = [action.row, ...next[action.bucket]];
      return { ...state, data: withCounts({ ...state.data, ...next }) };
    }
    case "decide/failed":
      if (action.viewGen !== state.viewGen) return state;
      return { ...state, data: action.snapshot };
    case "seen/success": {
      if (!state.data) return state;
      const cutoff = new Date(action.cutoff).getTime();
      const data = mapRows(state.data, (r) =>
        r.newState && ts(r) <= cutoff ? { ...r, newState: null } : r
      );
      return { ...state, data: withCounts(data) };
    }
    default:
      return state;
  }
}
