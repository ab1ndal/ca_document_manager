import { viewQuery } from "./viewGroups.js";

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
 * Report a browser-built export (kind "excel" | "inc3_log") for the project's audit log.
 * Fire and forget: never throws, never delays or blocks the export.
 */
export function auditExport(api, { kind, view, group = null, rows = 0 }) {
  if (typeof api?.post !== "function") return;
  const body = { kind, view: String(view ?? "").slice(0, 200), group: group || null, rows: Math.max(0, Number(rows) || 0) };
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
  // read: how to consume the successful response (inside the deadline, so slow bodies time out too).
  function send(path, init, opts, read) {
    return withDeadline(async (signal) => {
      const token = await getToken();
      const headers = { ...(init.headers || {}), Authorization: `Bearer ${token}` };
      let res;
      try {
        res = await fetch(`${API_BASE}${path}`, { ...init, headers, signal });
      } catch (e) {
        if (e instanceof TypeError) throw new ApiError(0, null);
        throw e;
      }
      if (!res.ok) throw toError(res.status, await readBody(res));
      return read(res);
    }, opts);
  }

  const jsonInit = (body, method = "POST") => ({
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });

  const base = {
    /** opts: {timeoutMs, signal} */
    get: (path, opts) => send(path, {}, opts, (res) => res.json()),
    post: (path, body, opts) => send(path, jsonInit(body), opts, (res) => res.json()),
    put: (path, body, opts) => send(path, jsonInit(body, "PUT"), opts, (res) => res.json()),
    patch: (path, body, opts) => send(path, jsonInit(body, "PATCH"), opts, (res) => res.json()),
    // 204 No Content (e.g. a deleted highlight rule) has no body to read
    del: (path, opts) => send(path, { method: "DELETE" }, opts, (res) => (res.status === 204 ? null : res.json())),
    /** GET a blob, or POST `opts.body` as JSON when given (e.g. an attachments zip). */
    blob: (path, opts = {}) => {
      const { body, ...rest } = opts;
      return send(path, body === undefined ? {} : jsonInit(body), rest, (res) => res.blob());
    },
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
export const viewPath = (view) => `/views/${encodeURIComponent(view)}`;

/** A view by name, with the search text, the columns' fields and the group (default omitted). */
export function viewUrl(view, q, fields, group) {
  return `${viewPath(view)}${viewQuery(q, fields, group)}`;
}
