import { mergePeopleMaps } from "./people.js";
import { dropSuggestions, remainingSuggestions } from "./autofill.js";

const BUCKETS = ["items", "review", "rejected"];

/**
 * The view's Person labels (`data.internalPeople`): one map per view, merged from every answer
 * that carries one (rows, decision, NYA value PUT 200 / 409, detail read, the people list); a
 * later entry for an id replaces the earlier one. `data` itself when nothing changes.
 */
function withPeople(data, people) {
  if (!data || !people || typeof people !== "object") return data;
  const merged = mergePeopleMaps(data.internalPeople, people);
  return merged === data.internalPeople ? data : { ...data, internalPeople: merged };
}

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
  // "<rfiId>|<key>" -> {rfiId, key, value, status: "saving"|"failed"|"conflict"|"held", base,
  // theirs?, reason?, by?, byYou?} ("held": refused or taken over while someone else edited the
  // cell; reason "locked" | "taken_over" | "gone")
  edits: {},
  // "<rfiId>|<key>" -> {updatedAt, updatedBy} of the last write seen (this tab's or a live one; tooltips)
  lastChange: {},
  // "<rfiId>|<key>" -> when a teammate's live value arrived (ms; the "updated" mark)
  flash: {},
  // the reqId of the rows load in flight (null: none); live cells arriving meanwhile are kept in
  // `liveBuffer` and re-applied over the loaded rows, so an older snapshot never hides them
  inFlight: null,
  liveBuffer: [],
};

export const editKey = (rfiId, key) => `${rfiId}|${key}`;

function withoutKey(obj, k) {
  if (!(k in obj)) return obj;
  const next = { ...obj };
  delete next[k];
  return next;
}

/** Set an NYA value (and its version) on one row of every bucket; other rows keep their identity. */
/**
 * Whether a stored value at `version` may replace the row's: never an older version (a late save
 * or conflict answer after a newer live value), and an equal one only over a cut Notes preview
 * (the whole text of the same version). An unknown version replaces only an unknown one.
 */
function newerOrFull(row, key, version) {
  const have = row._internal?.[key];
  if (have == null) return true;
  if (version == null) return false;
  if (version > have) return true;
  return version === have && Array.isArray(row._internalTrunc) && row._internalTrunc.includes(key);
}

function patchInternal(data, rfiId, key, value, version, { clearEarlier = false } = {}) {
  const next = { ...data };
  for (const b of BUCKETS) {
    const rows = data[b] || [];
    if (!rows.some((r) => r.id === rfiId)) continue;
    next[b] = rows.map((r) => {
      if (r.id !== rfiId || !newerOrFull(r, key, version)) return r;
      const row = { ...r, _internal: { ...(r._internal || {}), [key]: version } };
      if (value === null || value === undefined) delete row[key];
      else row[key] = value;
      if (Array.isArray(r._internalTrunc) && r._internalTrunc.includes(key)) {
        row._internalTrunc = r._internalTrunc.filter((k) => k !== key);
      }
      if (clearEarlier && Array.isArray(r._earlierRound)) row._earlierRound = r._earlierRound.filter((k) => k !== key);
      // auto-fill suggestions the new value now holds are gone (an added "+N" too); a cleared
      // cell has none (the server offers them on a person's value only; null names no type)
      if (r._suggest?.[key]) {
        const type = Array.isArray(value) ? "files" : "text";
        const left = value == null ? [] : remainingSuggestions({ type }, value, r._suggest[key]);
        row._suggest = withSuggest(r._suggest, key, left);
      }
      return row;
    });
  }
  return next;
}

/** A failed (or held) edit whose value the server now holds was saved after all: drop it. */
function dropSavedFailures(edits, data, same) {
  let next = edits;
  for (const [k, e] of Object.entries(edits)) {
    if (e.status !== "failed" && e.status !== "held") continue;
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

// `_suggest` with `key`'s list replaced (dropped when empty)
function withSuggest(suggest, key, list) {
  const next = { ...(suggest || {}) };
  if (list.length) next[key] = list;
  else delete next[key];
  return next;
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

// the decision keys every review round row of one RFI shares (Accept / Reject is per RFI)
const DECISION_KEYS = ["decision", "decisionVersion", "decisionStale"];

/**
 * After a decision on one review round row of a reopened RFI (`row.rfiId`), its other round
 * rows (same `rfiId`) take the same decision and land in the same bucket: the decision is the
 * RFI's, so they move together. A row without `rfiId` (an RFI never reopened) changes nothing.
 */
function withRoundSiblings(data, row, bucket) {
  const rid = row?.rfiId;
  if (rid == null || !data) return data;
  let next = data;
  for (const b of BUCKETS) {
    for (const r of data[b] || []) {
      if (r?.rfiId !== rid || r.id === row.id) continue;
      const sib = { ...r };
      for (const k of DECISION_KEYS) {
        if (k in row) sib[k] = row[k];
        else delete sib[k];
      }
      next = placeRow(next, r.id, sib, BUCKETS.includes(bucket) ? bucket : undefined);
    }
  }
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

/**
 * Teammates' live NYA values ({itemId, key, value, version, updatedAt, updatedBy, trunc}) over
 * the rows, in one pass over the buckets: a cell lands only when its version is newer than the
 * row's (replays are harmless). Rows without a newer cell keep their identity. -> {data, applied}.
 */
function applyCells(data, cells) {
  const byRow = new Map();
  for (const c of cells) {
    if (!c || c.itemId == null || !c.key || !Number.isFinite(c.version)) continue;
    if (!byRow.has(c.itemId)) byRow.set(c.itemId, []);
    byRow.get(c.itemId).push(c);
  }
  const applied = [];
  if (!data || !byRow.size) return { data, applied };
  let next = data;
  for (const b of BUCKETS) {
    const rows = data[b] || [];
    let changed = false;
    const out = rows.map((r) => {
      const mine = byRow.get(r.id);
      if (!mine) return r;
      let row = r;
      for (const c of mine) {
        if (!(c.version > (row._internal?.[c.key] ?? 0))) continue;
        if (row === r) row = { ...r };
        row._internal = { ...(row._internal || {}), [c.key]: c.version };
        if (c.value === null || c.value === undefined) delete row[c.key];
        else row[c.key] = c.value;
        const trunc = Array.isArray(row._internalTrunc) ? row._internalTrunc.filter((k) => k !== c.key) : [];
        if (c.trunc) trunc.push(c.key);
        if (c.trunc || Array.isArray(row._internalTrunc)) row._internalTrunc = trunc;
        if (Array.isArray(row._earlierRound)) row._earlierRound = row._earlierRound.filter((k) => k !== c.key);
        applied.push(c);
      }
      if (row !== r) changed = true;
      return row;
    });
    if (changed) {
      if (next === data) next = { ...data };
      next[b] = out;
    }
  }
  return { data: next, applied };
}

/** live/cell, live/cells: apply over the rows; buffered too while a rows load is in flight. */
function applyLive(state, cells, at) {
  const { data, applied } = applyCells(state.data, cells);
  const buffered = state.inFlight != null;
  if (!applied.length && !buffered) return state;
  const next = { ...state, data };
  if (buffered) next.liveBuffer = [...(state.liveBuffer || []), ...cells];
  if (applied.length) {
    const lastChange = { ...state.lastChange };
    const flash = { ...state.flash };
    for (const c of applied) {
      const k = editKey(c.itemId, c.key);
      lastChange[k] = { updatedAt: c.updatedAt ?? null, updatedBy: c.updatedBy ?? null };
      flash[k] = at;
    }
    next.lastChange = lastChange;
    next.flash = flash;
  }
  return next;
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
        flash: changed ? {} : state.flash || {},
        inFlight: action.reqId,
        // a reload of the same list keeps what earlier loads buffered (re-applied by version)
        liveBuffer: changed ? [] : state.liveBuffer || [],
      };
    }
    case "load/cached":
      // Show the last good response for this view at once while the server load runs.
      if (action.reqId !== state.reqId || state.data) return state;
      return { ...state, data: action.data, fromCache: true };
    case "load/success": {
      if (action.reqId !== state.reqId) return state;
      // live values that arrived during the load win over the (older) snapshot by version
      const buffer = state.liveBuffer || [];
      const loaded = buffer.length ? applyCells(action.data, buffer).data : action.data;
      // labels the earlier answers of this list brought stay known; the new answer's win
      const data = loaded && state.data?.internalPeople && loaded !== state.data
        ? { ...loaded, internalPeople: mergePeopleMaps(state.data.internalPeople, loaded.internalPeople) }
        : loaded;
      return {
        ...state,
        loading: false,
        data,
        fromCache: !!action.fromCache,
        error: action.error ?? null,
        edits: action.same ? dropSavedFailures(state.edits, data, action.same) : state.edits,
        inFlight: null,
        liveBuffer: [],
      };
    }
    case "load/failure":
      // the buffered cells are already on the rows still shown
      if (action.reqId !== state.reqId) return state;
      return { ...state, loading: false, error: action.error ?? null, inFlight: null, liveBuffer: [] };
    case "decide/optimistic": {
      if (action.viewGen !== state.viewGen || !state.data) return state;
      const pending = { ...state.pending, [action.rfiId]: true };
      const current = findBucket(state.data, action.rfiId);
      if (!current) return { ...state, pending };
      const old = state.data[current].find((r) => r.id === action.rfiId);
      const row = { ...old, decision: action.decision, decisionStale: false };
      // `bucket` (optional): where the row is expected to land, so it moves at once.
      const placed = action.bucket
        ? placeRow(state.data, action.rfiId, row, action.bucket)
        : mapRows(state.data, (r) => (r.id === action.rfiId ? row : r));
      const data = withRoundSiblings(placed, row, action.bucket);
      return { ...state, data, pending };
    }
    case "decide/settled": {
      if (action.viewGen !== state.viewGen || !state.data) return state;
      const id = action.row?.id ?? action.rfiId;
      const pending = withoutPending(state.pending, id);
      if (id == null) return { ...state, pending };
      const placed = placeRow(state.data, id, action.row ?? null, action.bucket);
      // the RFI's other round rows follow (a row gone from the view leaves them to a reload)
      const data = action.row ? withRoundSiblings(placed, action.row, action.bucket) : placed;
      return { ...state, data: withPeople(data, action.people), pending };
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
      const { value, version, updatedAt, updatedBy, internalPeople } = action.result || {};
      const data = state.data
        ? withPeople(patchInternal(state.data, action.rfiId, action.key, value ?? null, version ?? null, { clearEarlier: true }), internalPeople)
        : state.data;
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
      const patched = cur && state.data ? patchInternal(state.data, action.rfiId, action.key, cur.value ?? null, cur.version ?? null) : state.data;
      const data = withPeople(patched, action.people);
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
      return { ...state, data: withPeople(patchInternal(state.data, action.rfiId, action.key, action.value ?? null, action.version ?? null), action.people) };
    }
    case "people/merge":
      // labels read elsewhere (a detail read, the project's people list after a people change)
      if (action.view != null && action.view !== state.view) return state;
      return state.data ? { ...state, data: withPeople(state.data, action.people) } : state;
    case "suggest/dismissed":
      // auto-fill suggestions a person dismissed on one cell (stored by the server)
      if (!state.data) return state;
      return {
        ...state,
        data: mapRows(state.data, (r) =>
          r.id === action.rfiId && r._suggest?.[action.key]
            ? { ...r, _suggest: withSuggest(r._suggest, action.key, dropSuggestions(r._suggest[action.key], action.values)) }
            : r
        ),
      };
    case "internal/discard":
      return { ...state, edits: withoutKey(state.edits, editKey(action.rfiId, action.key)) };
    case "internal/held": {
      // The typed text of an editor that couldn't save (someone else edits the cell, took it
      // over, or it is gone from the view): kept as an unsaved edit with Retry / Review.
      if (action.viewGen != null && action.viewGen !== state.viewGen) return state;
      const k = editKey(action.rfiId, action.key);
      const prev = state.edits[k];
      const row = state.data ? BUCKETS.flatMap((b) => state.data[b] || []).find((r) => r.id === action.rfiId) : null;
      const base = prev?.base ?? action.base ?? (row ? { value: row[action.key] ?? null, version: row._internal?.[action.key] ?? null } : null);
      const edit = {
        ...(prev || {}),
        rfiId: action.rfiId,
        key: action.key,
        value: action.value,
        status: "held",
        base,
        reason: action.reason ?? null,
        by: action.by ?? null,
        byYou: !!action.byYou,
      };
      return { ...state, edits: { ...state.edits, [k]: edit } };
    }
    case "live/cell":
    case "live/cells": {
      if (action.view != null && action.view !== state.view) return state;
      const cells = action.type === "live/cells" ? action.cells || [] : [action];
      return applyLive(state, cells, action.at ?? Date.now());
    }
    case "live/stamp":
      // the live stream already brought every change this stamp counts: no reload
      if (!state.data || action.stamp == null || state.data.internalStamp === action.stamp) return state;
      return { ...state, data: { ...state.data, internalStamp: action.stamp } };
    case "flash/expire":
      if (!state.flash || !(action.k in state.flash)) return state;
      return { ...state, flash: withoutKey(state.flash, action.k) };
    default:
      return state;
  }
}
