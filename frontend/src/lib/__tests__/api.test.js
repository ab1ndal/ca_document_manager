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
    const { createApi, viewUrl } = await load();
    fetch.mockResolvedValue(resp(200, { ok: 1 }));
    const api = createApi(async () => "tok");
    expect(await api.get(viewUrl("INC 3", "a b", ["x", "y"]))).toEqual({ ok: 1 });
    const [url, init] = fetch.mock.calls[0];
    expect(url).toContain("/api/views/INC%203?q=a+b&fields=x%2Cy");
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
  });

  it("network TypeError becomes ApiError(0)", async () => {
    const { createApi, ApiError } = await load();
    fetch.mockRejectedValue(new TypeError("Failed to fetch"));
    const e = await createApi(async () => "t").get("/x").catch((err) => err);
    expect(e).toBeInstanceOf(ApiError);
    expect(e.status).toBe(0);
  });
});
