import { DEFAULT_KIND, normalizeKind } from "./itemKinds.js";

export const API_BASE = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(status, body) {
    super(`API error ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}
export class AuthError extends ApiError {
  constructor(body) { super(401, body); this.name = "AuthError"; }
}
export class ForbiddenError extends ApiError {
  constructor(body) { super(403, body); this.name = "ForbiddenError"; }
}
export class AccDisconnectedError extends ApiError {
  constructor(body) { super(409, body); this.name = "AccDisconnectedError"; }
}
export class ConflictError extends ApiError {
  constructor(row, body) {
    super(409, body);
    this.name = "ConflictError";
    this.row = row ?? null;
    this.bucket = body?.bucket ?? null;
  }
}
export class NotFoundError extends ApiError {
  constructor(body) { super(404, body); this.name = "NotFoundError"; }
}
/**
 * 423: someone else is editing the NYA cell (`body` = {error: "locked", name, ttlMs, otherTab}).
 * `holder` = their display name (`name` is the error class's own field), `otherTab` = it is the
 * caller's own other tab.
 */
export class LockedError extends ApiError {
  constructor(body) {
    super(423, body);
    this.name = "LockedError";
    this.holder = body?.name || null;
    this.ttlMs = Number.isFinite(body?.ttlMs) ? body.ttlMs : null;
    this.otherTab = !!body?.otherTab;
  }
}
/** The request did not finish within its timeout. status 0 = treated like "offline". */
export class TimeoutError extends ApiError {
  constructor(timeoutMs) {
    super(0, null);
    this.name = "TimeoutError";
    this.message = `Request timed out after ${timeoutMs} ms`;
    this.timeoutMs = timeoutMs;
  }
}

/**
 * Words for a 503: sign-in can't be checked (Entra's keys unreachable, `auth_unavailable`),
 * else the database is down.
 */
export function unavailableText(err) {
  return err?.body?.error === "auth_unavailable"
    ? "Sign-in can't be checked right now — please try again in a minute."
    : "The database is unavailable right now.";
}

/**
 * Report a browser-built export (kind "excel" | "inc3_log" | "dashboard" | "submittal_log") for
 * the project's audit log; `itemKind` is sent for a kind other than RFIs (the RFI body as before).
 * Fire and forget: never throws, never delays or blocks the export.
 */
export function auditExport(api, { kind, view, group = null, rows = 0, itemKind = null }) {
  if (typeof api?.post !== "function") return;
  const body = { kind, view: String(view ?? "").slice(0, 200), group: group || null, rows: Math.max(0, Number(rows) || 0) };
  if (itemKind && itemKind !== "rfi") body.itemKind = itemKind;
  Promise.resolve()
    .then(() => api.post("/audit/export", body, { timeoutMs: 10000 }))
    .catch(() => {});
}

/** Every request has a timeout; callers pass a shorter one where the UI waits on it. */
export const DEFAULT_TIMEOUT_MS = 30000;

export const isAbortError = (e) => e?.name === "AbortError";

async function readBody(res) {
  try { return await res.json(); } catch { return null; }
}

function toError(status, body) {
  if (status === 401) return new AuthError(body);
  if (status === 403) return new ForbiddenError(body);
  if (status === 404) return new NotFoundError(body);
  if (status === 423) return new LockedError(body);
  if (status === 409) {
    if (body?.error === "acc_disconnected") return new AccDisconnectedError(body);
    return new ConflictError(body?.row, body);
  }
  return new ApiError(status, body);
}

/**
 * Run `work(signal)` with a timeout and an optional caller signal.
 * Timeout -> TimeoutError; caller abort -> the AbortError propagates (callers ignore it).
 */
async function withDeadline(work, { timeoutMs = DEFAULT_TIMEOUT_MS, signal } = {}) {
  const ctrl = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => { timedOut = true; ctrl.abort(); }, timeoutMs);
  const onAbort = () => ctrl.abort();
  if (signal) {
    if (signal.aborted) ctrl.abort();
    else signal.addEventListener("abort", onAbort, { once: true });
  }
  // Resolves/rejects as soon as the controller aborts, even if `work` ignores the signal
  // (e.g. token acquisition), so nothing the UI waits on can hang past the deadline.
  const aborted = new Promise((_, reject) => {
    const fail = () => reject(timedOut ? new TimeoutError(timeoutMs) : abortError());
    if (ctrl.signal.aborted) fail();
    else ctrl.signal.addEventListener("abort", fail, { once: true });
  });
  aborted.catch(() => {});
  try {
    return await Promise.race([work(ctrl.signal), aborted]);
  } catch (e) {
    if (timedOut) throw new TimeoutError(timeoutMs);
    if (ctrl.signal.aborted) throw isAbortError(e) ? e : abortError();
    throw e;
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener("abort", onAbort);
  }
}

function abortError() {
  const e = new Error("Aborted");
  e.name = "AbortError";
  return e;
}

export function createApi(getToken) {
  // The last token a request used: a release on `pagehide` can't wait for MSAL (async), so it
  // sends this one (best effort; the lock's 20 s lease is the guarantee).
  let lastToken = null;
  const fetchToken = async (...args) => {
    const token = await getToken(...args);
    if (token) lastToken = token;
    return token;
  };

  // read: how to consume the successful response (inside the deadline, so slow bodies time out too).
  // opts.fireAndForget: no deadline race (a keepalive request on pagehide must never be aborted);
  // opts.cachedToken: send the last token when there is one, without asking for a new one.
  function send(path, init, opts, read) {
    const work = async (signal) => {
      const token = opts?.cachedToken && lastToken ? lastToken : await fetchToken();
      const headers = { ...(init.headers || {}), Authorization: `Bearer ${token}` };
      let res;
      try {
        const extra = opts?.keepalive ? { keepalive: true } : {};
        res = await fetch(`${API_BASE}${path}`, { ...init, ...extra, headers, signal });
      } catch (e) {
        if (e instanceof TypeError) throw new ApiError(0, null);
        throw e;
      }
      if (!res.ok) throw toError(res.status, await readBody(res));
      try {
        opts?.onResponse?.(res); // e.g. Server-Timing for telemetry; never fails the call
      } catch {
        // ignored
      }
      return read(res);
    };
    if (opts?.fireAndForget) return work(opts?.signal);
    return withDeadline(work, opts);
  }

  const jsonInit = (body, method = "POST") => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });

  const base = {
    /** The app's bearer token (the live stream fetches one per connection attempt). */
    getToken: fetchToken,
    /** An absolute URL of an API path (the live stream fetches it itself). */
    url: (path) => `${API_BASE}${path}`,
    /**
     * opts: {timeoutMs, signal, keepalive, onResponse(res) (before the body is read),
     * fireAndForget, cachedToken}
     */
    get: (path, opts) => send(path, {}, opts, (res) => res.json()),
    post: (path, body, opts) => send(path, jsonInit(body), opts, (res) => res.json()),
    // 204 No Content (e.g. /api/client-events): the body is never read
    postNoContent: (path, body, opts) => send(path, jsonInit(body), opts, () => null),
    put: (path, body, opts) => send(path, jsonInit(body, "PUT"), opts, (res) => res.json()),
    patch: (path, body, opts) => send(path, jsonInit(body, "PATCH"), opts, (res) => res.json()),
    // 204 No Content (e.g. a deleted highlight rule) has no body to read
    del: (path, opts) => send(path, { method: "DELETE" }, opts, (res) => (res.status === 204 ? null : res.json())),
    /** GET a blob, or POST `opts.body` as JSON when given (e.g. an attachments zip). */
    blob: (path, opts = {}) => {
      const { body, ...rest } = opts;
      return send(path, body === undefined ? {} : jsonInit(body), rest, (res) => res.blob());
    },
    /**
     * POST a raw body (a File / Blob / string) with its own Content-Type, never multipart: the
     * NYA list's users-file import reads the bytes as they are (people-directory R2.7 S5).
     */
    postRaw: (path, body, contentType, opts) =>
      send(path, { method: "POST", headers: { "Content-Type": contentType }, body }, opts, (res) => res.json()),
    /** POST a FormData (file upload). No Content-Type: the browser sets the multipart boundary. */
    postForm: (path, formData, opts) =>
      send(path, { method: "POST", body: formData }, opts, (res) => res.json()),
  };

  // One wrapper per project id, so effects keyed on the api object stay stable.
  const scoped = new Map();
  const forProject = (projectId) => {
    let api = scoped.get(projectId);
    if (!api) {
      const prefix = `/api/projects/${encodeURIComponent(projectId)}`;
      api = {
        get: (path, opts) => base.get(prefix + path, opts),
        post: (path, body, opts) => base.post(prefix + path, body, opts),
        postNoContent: (path, body, opts) => base.postNoContent(prefix + path, body, opts),
        getToken: fetchToken,
        url: (path) => base.url(prefix + path),
        put: (path, body, opts) => base.put(prefix + path, body, opts),
        patch: (path, body, opts) => base.patch(prefix + path, body, opts),
        del: (path, opts) => base.del(prefix + path, opts),
        blob: (path, opts) => base.blob(prefix + path, opts),
        postForm: (path, formData, opts) => base.postForm(prefix + path, formData, opts),
      };
      scoped.set(projectId, api);
    }
    return api;
  };

  return { ...base, forProject };
}

/** Project-relative: use with `api.forProject(id)`. */
/** GET /dashboard path (project-relative): `view` left out for project scope, `person` (a Person column id) when picked. */
export function dashboardUrl(viewId, weeks = 26, detail = false, person = null) {
  const p = new URLSearchParams();
  if (viewId) p.set("view", viewId);
  p.set("weeks", String(weeks));
  if (detail) p.set("detail", "1");
  if (person) p.set("person", person);
  return `/dashboard?${p.toString()}`;
}

export const viewPath = (view) => `/views/${encodeURIComponent(view)}`;

// ---------------------------------------------------------------- NYA columns
// Project-relative calls (`api` = api.forProject(id)). Every 409 but acc_disconnected is a
// ConflictError: callers tell the answers apart by `err.body?.error` ("conflict" |
// "column_archived" | "not_in_view" | "stale_view" | "duplicate_name" ...), never by class.

const isNotFound = (e) => e instanceof NotFoundError || e?.status === 404;

/**
 * GET /internal-columns[?all=1][&kind=] -> columns. 404 (a server without NYA columns) -> [].
 * RFIs ask today's URL (no kind); another kind adds `kind=`.
 */
export async function listInternalColumns(api, { all = false, kind = null } = {}, opts) {
  const params = new URLSearchParams();
  if (all) params.set("all", "1");
  if (kind && normalizeKind(kind) !== DEFAULT_KIND) params.set("kind", normalizeKind(kind));
  const qs = params.toString();
  try {
    const out = await api.get(qs ? `/internal-columns?${qs}` : "/internal-columns", opts);
    return Array.isArray(out?.columns) ? out.columns : [];
  } catch (e) {
    if (isNotFound(e)) return [];
    throw e;
  }
}

/** The detail panel's NYA fields of one RFI (whole Notes). */
export const internalValuesFor = (api, viewId, rfiId, opts) =>
  api.get(`${viewPath(viewId)}/internal-values?rfiId=${encodeURIComponent(rfiId)}`, opts);

/** POST /internal-columns {name, type, scope, viewId?, options?, addTo?} -> {column, view?}. */
export const createInternalColumn = (api, body, opts) => api.post("/internal-columns", body, opts);

/** PATCH {version, name?, options?} -> column. */
export const updateInternalColumn = (api, id, body, opts) =>
  api.patch(`/internal-columns/${encodeURIComponent(id)}`, body, opts);

export const archiveInternalColumn = (api, id, version, opts) =>
  api.post(`/internal-columns/${encodeURIComponent(id)}/archive`, { version }, opts);

export const restoreInternalColumn = (api, id, version, opts) =>
  api.post(`/internal-columns/${encodeURIComponent(id)}/restore`, { version }, opts);

/** Every value of one column (Project setup; audited on the server). */
export const internalColumnValues = (api, id, opts) =>
  api.get(`/internal-columns/${encodeURIComponent(id)}/values`, opts);

/**
 * The old Text values of a converted Person column for the RFIs it has no team for (the INC 3
 * log's "Engr" until a team is assigned): {texts: {rfiId: [{viewName, text, thisView}]}}.
 */
export const convertedTexts = (api, columnId, viewId, opts) =>
  api.get(`/internal-columns/${encodeURIComponent(columnId)}/converted-texts?view=${encodeURIComponent(viewId)}`, opts);

/**
 * The "Engr" tally strip's counts over the view's "With NYA now" group:
 * {person?, status?, groupTotal, today, warnings, internalPeople}, or {preparing: true} (202)
 * while the group is still being built.
 */
export const columnTally = (api, viewId, { person = "", status = "" } = {}, opts) => {
  const p = new URLSearchParams();
  if (person) p.set("person", person);
  if (status) p.set("status", status);
  return api.get(`${viewPath(viewId)}/column-tally?${p.toString()}`, opts);
};

/** -> {created, skipped, view}. */
export const copyInternalColumns = (api, viewId, { sourceIds, version, columns }, opts) =>
  api.post(`${viewPath(viewId)}/internal-columns/copy`, { sourceIds, version, columns }, opts);

/** -> {created, skipped, view}. */
export const addPresetColumns = (api, viewId, { layout, version, columns }, opts) =>
  api.post(`${viewPath(viewId)}/internal-columns/preset`, { layout, version, columns }, opts);

/** The view's log layouts; null when the server predates them (404). */
export async function viewLogLayouts(api, viewId, opts) {
  try {
    const out = await api.get(`${viewPath(viewId)}/log-layouts`, opts);
    return Array.isArray(out?.layouts) ? out.layouts : [];
  } catch (e) {
    if (isNotFound(e)) return null;
    throw e;
  }
}

// the project's log formats of one document kind (RFIs: the paths as before kinds)
const kindQuery = (kind) => (kind && kind !== "rfi" ? `?kind=${encodeURIComponent(kind)}` : "");
export const projectLogLayouts = (api, opts, kind = null) => api.get(`/log-layouts${kindQuery(kind)}`, opts);
export const setProjectLogLayouts = (api, ids, opts, kind = null) =>
  api.put(`/log-layouts${kindQuery(kind)}`, { layouts: ids }, opts);
/** {reviewDays: {layout id: days}}: the "Due (+N days)" days of the kind's log layouts. */
export const logReviewDays = (api, kind, opts) => api.get(`/log-review-days${kindQuery(kind)}`, opts);
export const setLogReviewDays = (api, kind, days, opts) => api.put(`/log-review-days${kindQuery(kind)}`, days, opts);

/**
 * One cell, compare-and-set: {rfiId, columnId, value, expectedVersion[, lease, session,
 * allowInactive]} -> {value, version, updatedAt, updatedBy, internalPeople}. `lease` / `session`
 * (the caller's cell edit lock) are sent only when given; 423 (someone else is editing the cell)
 * -> LockedError. `allowInactive` (Person; a PM / Admin who asked to show inactive people) lets
 * the save add someone inactive or left NYA (the server records it).
 */
export function setInternalValue(api, viewId, { rfiId, columnId, value, expectedVersion, lease, session, allowInactive }, opts) {
  const body = { rfiId, columnId, value, expectedVersion };
  if (lease) body.lease = lease;
  if (session) body.session = session;
  if (allowInactive) body.allowInactive = true;
  return api.put(`${viewPath(viewId)}/internal-values`, body, opts);
}

/**
 * Copy the previous listed revision row's NYA values into this submittal revision row's empty
 * cells (never over a value; locked cells skipped) -> {copied: [{column, version}],
 * skippedFilled, skippedLocked, skippedInvalid?, fromRevision}.
 */
export const carryForward = (api, viewId, itemId, opts) =>
  api.post(`${viewPath(viewId)}/internal-values/carry-forward`, { itemId }, opts);

/** Auto-fill suggestions a person dismissed on one cell (references as found, files by ref):
 * they never come back on that cell -> {dismissed}. */
export const dismissSuggestions = (api, viewId, { rfiId, columnId, values }, opts) =>
  api.post(`${viewPath(viewId)}/internal-values/dismiss`, { rfiId, columnId, values }, opts);

/** Undo a carry-forward: clear exactly `cells` ([{column, version}] it returned) -> {cleared, skippedChanged, skippedLocked}. */
export const undoCarryForward = (api, viewId, itemId, cells, opts) =>
  api.post(`${viewPath(viewId)}/internal-values/carry-forward/undo`, { itemId, cells }, opts);

// ---------------------------------------------------------------- cell edit locks + live
// Project-relative (`api` = api.forProject(id)). Bodies speak of items and columns, never of
// RFIs: every document kind uses the same calls.

const LOCK_TIMEOUT_MS = 4000;
const locksPath = (viewId) => `${viewPath(viewId)}/cell-locks`;

/**
 * Reserve one NYA cell for this tab's editor -> Lock + {lease, maxHoldMs}. 4 s timeout (the
 * editor is open already; nothing waits on it). 423 -> LockedError.
 */
export const acquireCellLock = (api, viewId, { itemId, columnId, session }, opts) =>
  api.post(locksPath(viewId), { itemId, columnId, session }, { timeoutMs: LOCK_TIMEOUT_MS, ...opts });

/** Heartbeat -> {ttlMs}; 410 {error: "lock_lost", reason: expired | taken_over | max_hold}. */
export const renewCellLock = (api, viewId, { itemId, columnId, lease }, opts) =>
  api.post(`${locksPath(viewId)}/renew`, { itemId, columnId, lease }, { timeoutMs: LOCK_TIMEOUT_MS, ...opts });

/**
 * Free the cell (204, idempotent). Best effort and safe on `pagehide`: keepalive, no deadline,
 * the last token the api used (no async token call). -> true when the server answered 2xx,
 * false otherwise; never throws.
 */
export function releaseCellLock(api, viewId, { itemId, columnId, lease }, opts) {
  try {
    return api
      .postNoContent(`${locksPath(viewId)}/release`, { itemId, columnId, lease }, {
        keepalive: true,
        fireAndForget: true,
        cachedToken: true,
        ...opts,
      })
      .then(
        () => true,
        () => false
      );
  } catch {
    return Promise.resolve(false);
  }
}

/** Take over someone's lock (or one's own from another tab) -> Lock + {lease}; 404 = free now. */
export const takeOverCellLock = (api, viewId, { itemId, columnId, session }, opts) =>
  api.post(`${locksPath(viewId)}/take-over`, { itemId, columnId, session }, { timeoutMs: 8000, ...opts });

/** The view's current locks -> {locks: [Lock]} (`session` marks this tab's own). */
export const cellLocks = (api, viewId, session, opts) =>
  api.get(session ? `${locksPath(viewId)}?session=${encodeURIComponent(session)}` : locksPath(viewId), opts);

/**
 * This tab's position in the view (live presence; 204, nothing stored). Positions: a short
 * deadline (the next send or heartbeat repeats it). A `leave` on `pagehide`: keepalive, no
 * deadline, the last token the api used (no async token call).
 */
export const sendPresence = (api, viewId, body, opts) =>
  api.postNoContent(`${viewPath(viewId)}/presence`, body, { timeoutMs: 5000, ...opts });

/** The absolute URL of the view's live stream for this tab (`since` is added by the reader). */
export const liveUrl = (api, viewId, session) =>
  api.url(`${viewPath(viewId)}/live?session=${encodeURIComponent(session)}`);

/**
 * POST /internal-columns/convert-to-person {columnIds, versions, valuesHash?, confirm}: the
 * preview (confirm false, writes nothing) or the conversion (people-directory Task 5b).
 */
export const convertColumnsToPerson = (api, body, opts) =>
  api.post("/internal-columns/convert-to-person", body, opts);

// ---------------------------------------------------------------- people (project directory)
// Project-relative (`api` = api.forProject(id)), except the NYA-list calls (`api` = the root api).

/**
 * GET /people -> {people, canSeeInactive, canManage}: every person of the project, every status
 * (a caller without manage_members gets {id, kind, name, initials, company, status} only).
 */
export const listPeople = (api, opts) => api.get("/people", opts);

/**
 * POST /people -> the person. {kind: "staff", firmPersonId, role, initials?, reactivate?} (from the
 * NYA list) | {kind: "outside_person" | "company", name, company?, email?, initials?,
 * confirmDuplicate?}.
 */
export const addPerson = (api, body, opts) => api.post("/people", body, opts);
export const addProjectPerson = addPerson;

/** PATCH /people/{id} {version, name?, company?, email?, initials?} -> the person (staff: initials only). */
export const updatePerson = (api, id, body, opts) => api.patch(`/people/${encodeURIComponent(id)}`, body, opts);

/** "Mark inactive on this project" / "Make active again" (compare-and-set on `version`) -> the person. */
export const setPersonActive = (api, id, active, version, opts) =>
  api.post(`/people/${encodeURIComponent(id)}/${active ? "active" : "inactive"}`, { version: version ?? null }, opts);

/** GET /people/candidates?q= -> {kept, new, truncated}: NYA staff a PM can add. */
export const peopleCandidates = (api, q, opts) =>
  api.get(`/people/candidates?q=${encodeURIComponent(q ?? "")}`, opts);

/** The NYA list (firm Admins; root api): GET /api/firm/people -> {people, refresh, ...}. */
export const listFirmPeople = (api, opts) => api.get("/api/firm/people", opts);

/** A firm person's NYA status ("active" | "inactive" | "left"), compare-and-set (root api). */
export const setFirmStatus = (api, id, status, version, opts) =>
  api.post(`/api/firm/people/${encodeURIComponent(id)}/status`, { status, version: version ?? null }, opts);

const firmPath = (id) => `/api/firm/people/${encodeURIComponent(id)}`;

/** Keep / Not NYA staff / Back to review for many people at once: {changes: [{id, state, version}]} -> {people}. */
export const reviewFirmPeople = (api, changes, opts) => api.post("/api/firm/people/review", { changes }, opts);

/** "Add a person" (someone not in Entra yet): {email, name, initials?} -> the person. */
export const addFirmPerson = (api, body, opts) => api.post("/api/firm/people", body, opts);

/** Name shown in the app ("" clears the override) and NYA-wide initials: {version, name?, initials?}. */
export const updateFirmPerson = (api, id, body, opts) => api.patch(firmPath(id), body, opts);

/** "Same person" / "New person" for a possible Entra link: decision "same" | "new". */
export const linkFirmPerson = (api, id, decision, version, opts) =>
  api.post(`${firmPath(id)}/link`, { decision, version: version ?? null }, opts);

/** Start an Entra refresh (202 {started}); 409 refresh_running / graph_off. */
export const startFirmRefresh = (api, opts) => api.post("/api/firm/people/refresh", {}, opts);

/** The refresh state (polled while one runs). */
export const firmRefreshState = (api, opts) => api.get("/api/firm/people/refresh", opts);

/** The Entra users file as the raw body: confirm false = preview (writes nothing), true = import. */
export const importFirmCsv = (api, file, confirm, opts) =>
  api.postRaw(`/api/firm/people/import-csv?confirm=${confirm ? 1 : 0}`, file, "text/csv", { timeoutMs: 60000, ...opts });

/** One NYA-list person's recent firm-wide activity (the admin audit route, newest first). */
export const firmPersonAudit = (api, id, opts) =>
  api.get(`/api/admin/audit?project=firm&person=${encodeURIComponent(id)}&limit=20`, opts);

/**
 * A 404 from a route an older API does not have (FastAPI's own `{detail}` answer), not the app's
 * `{error: "not_found"}` (an unknown project or person).
 */
export const isMissingRoute = (e) => isNotFound(e) && !e?.body?.error;

/**
 * Delete the project the scoped `api` points at (Admins; soft delete: hidden for everyone, the
 * data kept, restored by hand only) -> {deleted: true}. A 404 `not_found` (deleted already, e.g.
 * a retry after a lost answer, or by another Admin) counts as deleted:
 * {deleted: true, alreadyDeleted: true}. A 404 without that body (no such route) still throws.
 */
export const deleteProject = async (api, opts) => {
  try {
    return await api.del("", { timeoutMs: 15000, ...opts });
  } catch (e) {
    if (isNotFound(e) && !isMissingRoute(e)) return { deleted: true, alreadyDeleted: true };
    throw e;
  }
};
