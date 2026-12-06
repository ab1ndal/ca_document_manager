import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

async function load() {
  vi.resetModules();
  return import("../api.js");
}
const resp = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
  blob: async () => new Blob(["x"]),
});

describe("api", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it("empty VITE_API_BASE_URL is honoured (same-origin)", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    const { API_BASE, createApi } = await load();
    expect(API_BASE).toBe("");
    fetch.mockResolvedValue(resp(200, {}));
    await createApi(async () => "t").get("/api/x");
    expect(fetch.mock.calls[0][0]).toBe("/api/x");
  });

  it("attaches bearer and encodes view", async () => {
    const { createApi, viewPath } = await load();
    fetch.mockResolvedValue(resp(200, { ok: 1 }));
    const api = createApi(async () => "tok");
    expect(await api.get(`${viewPath("INC 3")}/rows`)).toEqual({ ok: 1 });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toContain("/views/INC%203/rows");
    expect(init.headers.Authorization).toBe("Bearer tok");
  });

  it("post sends JSON", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue(resp(200, { row: {} }));
    await createApi(async () => "t").post("/p", { a: 1 });
    const init = fetch.mock.calls[0][1];
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"a":1}');
  });

  it("maps errors", async () => {
    const m = await load();
    const api = m.createApi(async () => "t");
    const cases = [
      [401, {}, m.AuthError],
      [403, {}, m.ForbiddenError],
      [404, {}, m.NotFoundError],
      [409, { error: "acc_disconnected" }, m.AccDisconnectedError],
      [409, { error: "conflict", row: { id: "r" } }, m.ConflictError],
      [503, { error: "db_unavailable" }, m.ApiError],
    ];
    for (const [status, body, Cls] of cases) {
      fetch.mockResolvedValueOnce(resp(status, body));
      const e = await api.get("/x").catch((err) => err);
      expect(e).toBeInstanceOf(Cls);
      expect(e.status).toBe(status);
    }
    fetch.mockResolvedValueOnce(resp(409, { error: "conflict", row: { id: "r" } }));
    expect((await api.get("/x").catch((e) => e)).row).toEqual({ id: "r" });
    fetch.mockResolvedValueOnce(resp(409, { error: "conflict", row: { id: "r" }, bucket: "review" }));
    expect((await api.get("/x").catch((e) => e)).bucket).toBe("review");
  });

  it("network TypeError becomes ApiError(0)", async () => {
    const { createApi, ApiError } = await load();
    fetch.mockRejectedValue(new TypeError("Failed to fetch"));
    const e = await createApi(async () => "t").get("/x").catch((err) => err);
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(0);
  });

  // fetch that never settles unless its signal aborts
  const hangingFetch = () =>
    vi.fn((url, init) => new Promise((_, reject) => {
      init.signal.addEventListener("abort", () => {
        const e = new Error("aborted");
        e.name = "AbortError";
        reject(e);
      });
    }));

  it("times out with TimeoutError (status 0) and aborts the fetch", async () => {
    vi.useFakeTimers();
    try {
      const { createApi, TimeoutError, ApiError } = await load();
      const f = hangingFetch();
      vi.stubGlobal("fetch", f);
      const p = createApi(async () => "t").get("/x", { timeoutMs: 8000 }).catch((e) => e);
      await vi.advanceTimersByTimeAsync(8000);
      const e = await p;
      expect(e).toBeInstanceOf(TimeoutError);
      expect(e).toBeInstanceOf(ApiError);
      expect(e.status).toBe(0);
      expect(f.mock.calls[0][1].signal.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("times out even when token acquisition hangs", async () => {
    vi.useFakeTimers();
    try {
      const { createApi, TimeoutError } = await load();
      const p = createApi(() => new Promise(() => {})).post("/x", {}, { timeoutMs: 15000 }).catch((e) => e);
      await vi.advanceTimersByTimeAsync(15000);
      expect(await p).toBeInstanceOf(TimeoutError);
      expect(fetch).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("caller abort rejects with AbortError, not an ApiError", async () => {
    const { createApi, ApiError, isAbortError } = await load();
    vi.stubGlobal("fetch", hangingFetch());
    const ctrl = new AbortController();
    const p = createApi(async () => "t").get("/x", { signal: ctrl.signal }).catch((e) => e);
    await Promise.resolve();
    ctrl.abort();
    const e = await p;
    expect(isAbortError(e)).toBe(true);
    expect(e).not.toBeInstanceOf(ApiError);
  });

  it("always passes an abort signal (default timeout)", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue(resp(200, {}));
    await createApi(async () => "t").get("/x");
    expect(fetch.mock.calls[0][1].signal).toBeInstanceOf(AbortSignal);
  });

  it("blob POSTs JSON when a body is given", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue(resp(200, {}));
    const b = await createApi(async () => "t").blob("/api/acc/download-zip", { body: { storageUrn: "u" } });
    expect(b).toBeInstanceOf(Blob);
    const init = fetch.mock.calls[0][1];
    expect(init.method).toBe("POST");
    expect(init.body).toBe('{"storageUrn":"u"}');
    expect(init.headers["Content-Type"]).toBe("application/json");
  });

  it("blob without body is a GET", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue(resp(200, {}));
    await createApi(async () => "t").blob("/f");
    expect(fetch.mock.calls[0][1].method).toBeUndefined();
  });

  it("viewPath is project-relative", async () => {
    const { viewPath } = await load();
    expect(viewPath("INC 3")).toBe("/views/INC%203");
  });

  it("put, patch and del send their methods", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue(resp(200, {}));
    const api = createApi(async () => "t");
    await api.put("/a", { x: 1 });
    await api.patch("/b", { y: 2 });
    await api.del("/c");
    const [put, patch, del] = fetch.mock.calls.map((c) => c[1]);
    expect(put.method).toBe("PUT");
    expect(put.body).toBe('{"x":1}');
    expect(patch.method).toBe("PATCH");
    expect(patch.body).toBe('{"y":2}');
    expect(del.method).toBe("DELETE");
    expect(del.body).toBeUndefined();
  });

  it("del resolves to null on 204 No Content", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue({ ok: true, status: 204, json: async () => { throw new SyntaxError("Unexpected end of JSON input"); } });
    await expect(createApi(async () => "t").del("/rule")).resolves.toBeNull();
  });

  it("forProject prefixes and encodes the project id", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    const { createApi, viewPath } = await load();
    fetch.mockResolvedValue(resp(200, {}));
    const p = createApi(async () => "t").forProject("a b/c");
    await p.get(viewPath("INC 3"));
    await p.post("/views/refresh");
    await p.put("/platform-project", {});
    await p.patch("", { name: "n" });
    await p.del("/members/x");
    await p.blob("/download-zip", { body: {} });
    expect(fetch.mock.calls.map((c) => [c[0], c[1].method])).toEqual([
      ["/api/projects/a%20b%2Fc/views/INC%203", undefined],
      ["/api/projects/a%20b%2Fc/views/refresh", "POST"],
      ["/api/projects/a%20b%2Fc/platform-project", "PUT"],
      ["/api/projects/a%20b%2Fc", "PATCH"],
      ["/api/projects/a%20b%2Fc/members/x", "DELETE"],
      ["/api/projects/a%20b%2Fc/download-zip", "POST"],
    ]);
  });

  it("forProject is memoized per id", async () => {
    const { createApi } = await load();
    const api = createApi(async () => "t");
    expect(api.forProject("a")).toBe(api.forProject("a"));
    expect(api.forProject("a")).not.toBe(api.forProject("b"));
  });

  it("postForm sends FormData without a JSON content type and reads JSON", async () => {
    const { createApi } = await load();
    fetch.mockResolvedValue(resp(200, { ok: true }));
    const api = createApi(async () => "t");
    const form = new FormData();
    form.append("dryRun", "true");
    expect(await api.postForm("/x", form)).toEqual({ ok: true });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toContain("/x");
    expect(init.method).toBe("POST");
    expect(init.body).toBe(form);
    expect(init.headers.Authorization).toBe("Bearer t");
    expect(Object.keys(init.headers).map((k) => k.toLowerCase())).not.toContain("content-type");
  });

  it("forProject.postForm prefixes the project path and maps errors", async () => {
    const { createApi, ApiError } = await load();
    fetch.mockResolvedValueOnce(resp(200, {}));
    const p = createApi(async () => "t").forProject("p 1");
    const form = new FormData();
    await p.postForm("/fields/import", form);
    expect(fetch.mock.calls[0][0]).toContain("/api/projects/p%201/fields/import");
    expect(fetch.mock.calls[0][1].body).toBe(form);
    fetch.mockResolvedValueOnce(resp(413, { error: "file_too_large" }));
    const e = await p.postForm("/fields/import", form).catch((err) => err);
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(413);
  });
});

describe("unavailableText", () => {
  it("words a sign-in key outage apart from a database outage", async () => {
    const { ApiError, unavailableText } = await load();
    expect(unavailableText(new ApiError(503, { error: "auth_unavailable" }))).toMatch(/^Sign-in can't be checked right now/);
    expect(unavailableText(new ApiError(503, { error: "db_unavailable" }))).toBe("The database is unavailable right now.");
    expect(unavailableText(new ApiError(503, null))).toBe("The database is unavailable right now.");
  });
});

describe("auditExport", () => {
  it("posts a trimmed body and swallows failures", async () => {
    const { auditExport } = await load();
    const api = { post: vi.fn(() => Promise.reject(new Error("offline"))) };
    expect(auditExport(api, { kind: "inc3_log", view: "v".repeat(250), rows: -2 })).toBeUndefined();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.post).toHaveBeenCalledWith("/audit/export", { kind: "inc3_log", view: "v".repeat(200), group: null, rows: 0 }, { timeoutMs: 10000 });
    expect(() => auditExport(null, { kind: "excel" })).not.toThrow();
  });
});

describe("NYA column calls", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => vi.unstubAllGlobals());
  const proj = (impl) => ({ get: vi.fn(impl), post: vi.fn(impl), put: vi.fn(impl), patch: vi.fn(impl) });

  it("listInternalColumns: columns, ?all=1, and 404 (older server) -> []", async () => {
    const { listInternalColumns, NotFoundError } = await load();
    const api = proj(async () => ({ columns: [{ id: "hot" }] }));
    expect(await listInternalColumns(api)).toEqual([{ id: "hot" }]);
    expect(api.get).toHaveBeenLastCalledWith("/internal-columns", undefined);
    await listInternalColumns(api, { all: true });
    expect(api.get).toHaveBeenLastCalledWith("/internal-columns?all=1", undefined);
    const old = proj(async () => { throw new NotFoundError({}); });
    expect(await listInternalColumns(old)).toEqual([]);
    const down = proj(async () => { throw new Error("offline"); });
    await expect(listInternalColumns(down)).rejects.toThrow("offline");
  });

  it("setInternalValue maps 409 to ConflictError with current value", async () => {
    const { createApi, setInternalValue, ConflictError } = await load();
    fetch.mockResolvedValue(resp(409, { error: "conflict", value: "Theirs", version: 4, updatedAt: "t", updatedBy: "Ann Lee" }));
    const api = createApi(async () => "t").forProject("p1");
    const err = await setInternalValue(api, "INC 3", { rfiId: "r1", columnId: "hot", value: "Mine", expectedVersion: 3 }).catch((e) => e);
    expect(err).toBeInstanceOf(ConflictError);
    expect(err.body).toMatchObject({ error: "conflict", value: "Theirs", version: 4, updatedBy: "Ann Lee" });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toContain("/api/projects/p1/views/INC%203/internal-values");
    expect(init.method).toBe("PUT");
    expect(JSON.parse(init.body)).toEqual({ rfiId: "r1", columnId: "hot", value: "Mine", expectedVersion: 3 });
  });

  it("setInternalValue keeps body.error on 409 column_archived and not_in_view", async () => {
    const { createApi, setInternalValue } = await load();
    const api = createApi(async () => "t").forProject("p1");
    for (const error of ["column_archived", "not_in_view"]) {
      fetch.mockResolvedValueOnce(resp(409, { error }));
      const err = await setInternalValue(api, "v", { rfiId: "r", columnId: "c", value: null, expectedVersion: null }).catch((e) => e);
      expect(err.body.error).toBe(error);
    }
  });

  it("the other calls use their paths and bodies", async () => {
    const m = await load();
    const api = proj(async () => ({ ok: 1, layouts: [], fields: [] }));
    await m.internalValuesFor(api, "v 1", "r1");
    expect(api.get).toHaveBeenLastCalledWith("/views/v%201/internal-values?rfiId=r1", undefined);
    await m.createInternalColumn(api, { name: "Hot" });
    expect(api.post).toHaveBeenLastCalledWith("/internal-columns", { name: "Hot" }, undefined);
    await m.updateInternalColumn(api, "hot", { version: 2, name: "Hot RFIs" });
    expect(api.patch).toHaveBeenLastCalledWith("/internal-columns/hot", { version: 2, name: "Hot RFIs" }, undefined);
    await m.archiveInternalColumn(api, "hot", 3);
    expect(api.post).toHaveBeenLastCalledWith("/internal-columns/hot/archive", { version: 3 }, undefined);
    await m.restoreInternalColumn(api, "hot", 4);
    expect(api.post).toHaveBeenLastCalledWith("/internal-columns/hot/restore", { version: 4 }, undefined);
    await m.internalColumnValues(api, "hot");
    expect(api.get).toHaveBeenLastCalledWith("/internal-columns/hot/values", undefined);
    await m.copyInternalColumns(api, "v1", { sourceIds: ["a"], version: 2, columns: [] });
    expect(api.post).toHaveBeenLastCalledWith("/views/v1/internal-columns/copy", { sourceIds: ["a"], version: 2, columns: [] }, undefined);
    await m.addPresetColumns(api, "v1", { layout: "inc3-log", version: 2, columns: [] });
    expect(api.post).toHaveBeenLastCalledWith("/views/v1/internal-columns/preset", { layout: "inc3-log", version: 2, columns: [] }, undefined);
    await m.projectLogLayouts(api);
    expect(api.get).toHaveBeenLastCalledWith("/log-layouts", undefined);
    await m.setProjectLogLayouts(api, ["inc3-log"]);
    expect(api.put).toHaveBeenLastCalledWith("/log-layouts", { layouts: ["inc3-log"] }, undefined);
  });

  it("viewLogLayouts: layouts, and null on an older server (404)", async () => {
    const { viewLogLayouts, NotFoundError } = await load();
    const api = proj(async () => ({ layouts: [{ id: "inc3-log" }] }));
    expect(await viewLogLayouts(api, "v1")).toEqual([{ id: "inc3-log" }]);
    expect(api.get).toHaveBeenLastCalledWith("/views/v1/log-layouts", undefined);
    const old = proj(async () => { throw new NotFoundError({}); });
    expect(await viewLogLayouts(old, "v1")).toBeNull();
  });
});

describe("api telemetry hooks", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("onResponse receives the response; keepalive passed to fetch", async () => {
    const { createApi } = await load();
    const res = new Response(JSON.stringify({ ok: 1 }), {
      status: 200,
      headers: { "Server-Timing": "view;dur=12" },
    });
    fetch.mockResolvedValue(res);
    const onResponse = vi.fn();
    const api = createApi(async () => "t");
    expect(await api.get("/api/x", { onResponse, keepalive: true })).toEqual({ ok: 1 });
    expect(onResponse).toHaveBeenCalledWith(res);
    expect(fetch.mock.calls[0][1].keepalive).toBe(true);

    fetch.mockResolvedValue(new Response("{}", { status: 200 }));
    await api.get("/api/y", { onResponse: () => { throw new Error("hook"); } });
    expect("keepalive" in fetch.mock.calls[1][1]).toBe(false);
  });

  it("postNoContent resolves on 204 without reading a body", async () => {
    const { createApi } = await load();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    fetch.mockResolvedValue(new Response(null, { status: 204 }));
    const api = createApi(async () => "t");
    await expect(api.postNoContent("/api/client-events", { events: [] }, { keepalive: true })).resolves.toBeNull();
    const [url, init] = fetch.mock.calls[0];
    expect(url).toContain("/api/client-events");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ events: [] });
    expect(init.keepalive).toBe(true);
    expect(warn).not.toHaveBeenCalled();
  });
});

describe("cell lock calls", () => {
  const S = "S".repeat(16);
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("acquire, renew and take over send the right bodies", async () => {
    const { createApi, acquireCellLock, renewCellLock, takeOverCellLock, cellLocks } = await load();
    const api = createApi(async () => "t").forProject("p1");
    fetch.mockResolvedValue(resp(200, { lease: "L", lockId: "id", ttlMs: 20000 }));
    await acquireCellLock(api, "INC 3", { itemId: "r1", columnId: "hot", session: S });
    await renewCellLock(api, "INC 3", { itemId: "r1", columnId: "hot", lease: "L" });
    await takeOverCellLock(api, "INC 3", { itemId: "r1", columnId: "hot", session: S });
    await cellLocks(api, "INC 3", S);
    const calls = fetch.mock.calls.map(([url, init]) => [
      url.replace(/^.*\/api\/projects\/p1/, ""),
      init.method ?? "GET",
      init.body ? JSON.parse(init.body) : null,
    ]);
    expect(calls).toEqual([
      ["/views/INC%203/cell-locks", "POST", { itemId: "r1", columnId: "hot", session: S }],
      ["/views/INC%203/cell-locks/renew", "POST", { itemId: "r1", columnId: "hot", lease: "L" }],
      ["/views/INC%203/cell-locks/take-over", "POST", { itemId: "r1", columnId: "hot", session: S }],
      [`/views/INC%203/cell-locks?session=${S}`, "GET", null],
    ]);
  });

  it("acquire gives up after 4 s", async () => {
    vi.useFakeTimers();
    try {
      const { createApi, acquireCellLock, TimeoutError } = await load();
      vi.stubGlobal(
        "fetch",
        vi.fn((url, init) => new Promise((_, reject) => {
          init.signal.addEventListener("abort", () => reject(Object.assign(new Error("a"), { name: "AbortError" })));
        }))
      );
      const api = createApi(async () => "t").forProject("p1");
      const p = acquireCellLock(api, "v", { itemId: "r1", columnId: "hot", session: S }).catch((e) => e);
      await vi.advanceTimersByTimeAsync(4000);
      expect(await p).toBeInstanceOf(TimeoutError);
    } finally {
      vi.useRealTimers();
    }
  });

  it("423 is a LockedError with the holder's name", async () => {
    const { createApi, acquireCellLock, setInternalValue, LockedError, ApiError } = await load();
    const api = createApi(async () => "t").forProject("p1");
    fetch.mockResolvedValue(resp(423, { error: "locked", name: "Maria Lopez", ttlMs: 12000, otherTab: false }));
    const e = await acquireCellLock(api, "v", { itemId: "r1", columnId: "hot", session: S }).catch((x) => x);
    expect(e).toBeInstanceOf(LockedError);
    expect(e).toBeInstanceOf(ApiError);
    expect(e).toMatchObject({ status: 423, name: "LockedError", holder: "Maria Lopez", ttlMs: 12000, otherTab: false });
    expect(e.body.name).toBe("Maria Lopez");
    const s = await setInternalValue(api, "v", { rfiId: "r1", columnId: "hot", value: "x", expectedVersion: 1 }).catch((x) => x);
    expect(s).toBeInstanceOf(LockedError);
  });

  it("setInternalValue passes lease and session only when given", async () => {
    const { createApi, setInternalValue } = await load();
    const api = createApi(async () => "t").forProject("p1");
    fetch.mockResolvedValue(resp(200, { version: 2 }));
    await setInternalValue(api, "v", { rfiId: "r1", columnId: "hot", value: "x", expectedVersion: 1, lease: "L", session: S });
    await setInternalValue(api, "v", { rfiId: "r1", columnId: "hot", value: "x", expectedVersion: 1 });
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ rfiId: "r1", columnId: "hot", value: "x", expectedVersion: 1, lease: "L", session: S });
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ rfiId: "r1", columnId: "hot", value: "x", expectedVersion: 1 });
  });

  it("release uses keepalive and the last token, without asking for one, and no deadline", async () => {
    vi.useFakeTimers();
    try {
      const { createApi, releaseCellLock } = await load();
      const getToken = vi.fn(async () => "tok1");
      const api = createApi(getToken).forProject("p1");
      fetch.mockResolvedValueOnce(resp(200, {}));
      await api.get("/x"); // the api now holds tok1
      expect(getToken).toHaveBeenCalledTimes(1);
      let finish;
      fetch.mockImplementationOnce(() => new Promise((r) => {
        finish = r;
      }));
      const p = releaseCellLock(api, "v", { itemId: "r1", columnId: "hot", lease: "L" });
      await Promise.resolve();
      expect(getToken).toHaveBeenCalledTimes(1);
      expect(fetch).toHaveBeenCalledTimes(2);
      const [url, init] = fetch.mock.calls[1];
      expect(url).toContain("/api/projects/p1/views/v/cell-locks/release");
      expect(init.keepalive).toBe(true);
      expect(init.headers.Authorization).toBe("Bearer tok1");
      expect(JSON.parse(init.body)).toEqual({ itemId: "r1", columnId: "hot", lease: "L" });
      await vi.advanceTimersByTimeAsync(60000); // pagehide: no timeout race aborts it
      expect(init.signal?.aborted ?? false).toBe(false);
      finish({ ok: true, status: 204, json: async () => null });
      expect(await p).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("release without a known token asks for one; it never throws", async () => {
    const { createApi, releaseCellLock } = await load();
    const getToken = vi.fn(async () => "fresh");
    const api = createApi(getToken).forProject("p1");
    fetch.mockResolvedValueOnce({ ok: false, status: 500, json: async () => ({}) });
    expect(await releaseCellLock(api, "v", { itemId: "r1", columnId: "hot", lease: "L" })).toBe(false);
    expect(getToken).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][1].headers.Authorization).toBe("Bearer fresh");
    fetch.mockRejectedValueOnce(new TypeError("offline"));
    expect(await releaseCellLock(api, "v", { itemId: "r1", columnId: "hot", lease: "L" })).toBe(false);
  });

  it("liveUrl is absolute and carries the session, never a token", async () => {
    const { createApi, liveUrl, API_BASE } = await load();
    const api = createApi(async () => "t").forProject("p 1");
    expect(liveUrl(api, "INC 3", S)).toBe(`${API_BASE}/api/projects/p%201/views/INC%203/live?session=${S}`);
  });

  it("getToken is exposed for the stream and remembers the token", async () => {
    const { createApi, releaseCellLock } = await load();
    const getToken = vi.fn(async () => "tokS");
    const api = createApi(getToken).forProject("p1");
    expect(await api.getToken()).toBe("tokS");
    fetch.mockResolvedValueOnce({ ok: true, status: 204, json: async () => null });
    await releaseCellLock(api, "v", { itemId: "r1", columnId: "hot", lease: "L" });
    expect(getToken).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][1].headers.Authorization).toBe("Bearer tokS");
  });
});
