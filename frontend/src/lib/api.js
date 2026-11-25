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
  constructor(row, body) { super(409, body); this.name = "ConflictError"; this.row = row ?? null; }
}
export class NotFoundError extends ApiError {
  constructor(body) { super(404, body); this.name = "NotFoundError"; }
}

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

export function createApi(getToken) {
  async function send(path, init = {}) {
    const token = await getToken();
    const headers = { ...(init.headers || {}), Authorization: `Bearer ${token}` };
    let res;
    try {
      res = await fetch(`${API_BASE}${path}`, { ...init, headers });
    } catch (e) {
      if (e instanceof TypeError) throw new ApiError(0, null);
      throw e;
    }
    if (!res.ok) throw toError(res.status, await readBody(res));
    return res;
  }

  return {
    get: async (path) => (await send(path)).json(),
    post: async (path, body) =>
      (await send(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body ?? {}),
      })).json(),
    blob: async (path) => (await send(path)).blob(),
  };
}

export const viewPath = (view) => `/api/views/${encodeURIComponent(view)}`;

export function viewUrl(view, q, fields) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (fields && fields.length) params.set("fields", fields.join(","));
  const qs = params.toString();
  return `${viewPath(view)}${qs ? `?${qs}` : ""}`;
}
