// @vitest-environment jsdom
// useView with live updates: stamp adoption only while the stream covers the rows (council C2),
// the reservation passed with a save, a refused save kept as a held edit, Retry of a held edit.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { liveCovers, useView } from "../useView.js";
import { setViewStore } from "@/lib/viewCache";
import { ConflictError, LockedError } from "@/lib/api";
import { refusedToast } from "@/lib/cellLocks";

const HOT = { id: "hot", key: "nya:hot", name: "Hot", type: "text" };
const READ = "2026-12-06T10:00:00+00:00";
const rows = (extra = {}) => ({
  items: [{ id: "r1", customIdentifier: "05221", "nya:hot": "x", _internal: { "nya:hot": 4 } }],
  review: [],
  rejected: [],
  generatedAt: "t",
  internalStamp: "s1",
  internalReadAt: READ,
  internalColumnsStamp: "c1",
  ...extra,
});
const covered = (extra = {}) => ({ coveredSince: READ, covered: { columns: new Set(["hot"]), columnsStamp: "c1" }, ...extra });

function stubApi({ put, refresh, data = rows } = {}) {
  return {
    get: vi.fn(async () => data()),
    post: vi.fn(refresh || (async () => ({ done: true, changed: 0, internalStamp: "s1" }))),
    put: vi.fn(put || (async (_u, body) => ({ value: body.value, version: 5, updatedBy: "Me" }))),
  };
}
const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});

async function setup(api, fieldKeys = ["nya:hot"], onToast = vi.fn()) {
  const hook = renderHook(() => useView(api, { projectId: "p1", onToast }));
  act(() => {
    hook.result.current.load("v1", "", fieldKeys);
  });
  await flush();
  return { ...hook, onToast };
}

async function refreshWith(hook, api, live) {
  act(() => hook.result.current.setLiveCoverage(live));
  const before = api.get.mock.calls.length;
  await act(async () => {
    await hook.result.current.refresh();
  });
  await flush();
  return api.get.mock.calls.length - before;
}

describe("useView stamp adoption", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setViewStore(null);
  });
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("exposes the rows' read time and the reducer's dispatch", async () => {
    const api = stubApi();
    const h = await setup(api);
    expect(h.result.current.readAt).toBe(READ);
    expect(typeof h.result.current.dispatch).toBe("function");
  });

  it("adopts a moved stamp with no reload while the stream covers the rows", async () => {
    const api = stubApi({ refresh: async () => ({ changed: 0, internalStamp: "s2" }) });
    const h = await setup(api);
    expect(await refreshWith(h, api, covered())).toBe(0);
    expect(h.result.current.data.internalStamp).toBe("s2");
  });

  it("reloads when the stream doesn't cover the rows (first connect without catch-up)", async () => {
    const api = stubApi({ refresh: async () => ({ changed: 0, internalStamp: "s2" }) });
    const h = await setup(api);
    expect(await refreshWith(h, api, covered({ coveredSince: null }))).toBe(1);
  });

  it("reloads when a column changed since the rows were read", async () => {
    const api = stubApi({ refresh: async () => ({ changed: 0, internalStamp: "s2" }) });
    const h = await setup(api);
    expect(await refreshWith(h, api, covered({ covered: { columns: new Set(["hot"]), columnsStamp: "c2" } }))).toBe(1);
  });

  it("reloads when an NYA column on screen isn't one the stream sends", async () => {
    const api = stubApi({ refresh: async () => ({ changed: 0, internalStamp: "s2" }) });
    const h = await setup(api, ["nya:hot", "nya:other"]);
    expect(await refreshWith(h, api, covered())).toBe(1);
  });

  it("reloads when the refresh answer's own columns stamp differs", async () => {
    const api = stubApi({ refresh: async () => ({ changed: 0, internalStamp: "s2", internalColumnsStamp: "c9" }) });
    const h = await setup(api);
    expect(await refreshWith(h, api, covered())).toBe(1);
  });

  it("still reloads for ACC changes while covered", async () => {
    const api = stubApi({ refresh: async () => ({ changed: 2, internalStamp: "s2" }) });
    const h = await setup(api);
    expect(await refreshWith(h, api, covered())).toBe(1);
  });

  it("an unchanged stamp does nothing", async () => {
    const api = stubApi();
    const h = await setup(api);
    expect(await refreshWith(h, api, covered())).toBe(0);
  });
});

describe("liveCovers", () => {
  const data = rows();
  it("needs the same read time, columns stamp and every NYA key", () => {
    expect(liveCovers(covered(), data, ["nya:hot", "subject"], {})).toBe(true);
    expect(liveCovers(null, data, ["nya:hot"], {})).toBe(false);
    expect(liveCovers(covered({ coveredSince: "2026-12-06T09:00:00+00:00" }), data, ["nya:hot"], {})).toBe(false);
    expect(liveCovers(covered(), { ...data, internalReadAt: null }, ["nya:hot"], {})).toBe(false);
    expect(liveCovers(covered(), { ...data, internalColumnsStamp: "c0" }, ["nya:hot"], {})).toBe(false);
  });
});

describe("useView saves with live updates", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setViewStore(null);
  });
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("passes the reservation and session with the save", async () => {
    const api = stubApi();
    const h = await setup(api);
    await act(async () => {
      await h.result.current.setInternal(h.result.current.data.items[0], HOT, "y", { lease: "L1", session: "s".repeat(32) });
    });
    expect(api.put.mock.calls[0][1]).toEqual({ rfiId: "r1", columnId: "hot", value: "y", expectedVersion: 4, lease: "L1", session: "s".repeat(32) });
  });

  it("a 423 keeps the text as a held edit naming the holder", async () => {
    const api = stubApi({ put: async () => { throw new LockedError({ error: "locked", name: "Maria Lopez", ttlMs: 9000, otherTab: false }); } });
    const h = await setup(api);
    await act(async () => {
      await h.result.current.setInternal(h.result.current.data.items[0], HOT, "mine");
    });
    expect(h.result.current.edits["r1|nya:hot"]).toMatchObject({ status: "held", reason: "locked", by: "Maria Lopez", value: "mine" });
    expect(h.onToast).toHaveBeenCalledWith(refusedToast("Maria Lopez"), "warning", undefined);
  });

  it("holdInternal keeps an editor's text; Retry after the holder saved sends the old version", async () => {
    const api = stubApi({ put: async () => { throw Object.assign(new ConflictError(null, { error: "conflict", value: "theirs", version: 5 }), { body: { error: "conflict", value: "theirs", version: 5 } }); } });
    const h = await setup(api);
    act(() => h.result.current.holdInternal(h.result.current.data.items[0], HOT, "mine", "locked", "Maria Lopez"));
    expect(h.result.current.edits["r1|nya:hot"]).toMatchObject({ status: "held", base: { value: "x", version: 4 } });
    // the holder saves: their value arrives live
    act(() => h.result.current.dispatch({ type: "live/cell", itemId: "r1", key: "nya:hot", columnId: "hot", value: "theirs", version: 5, view: "v1", at: 1 }));
    await act(async () => {
      await h.result.current.retryInternal("r1", HOT);
    });
    expect(api.put.mock.calls[0][1].expectedVersion).toBe(4);
    expect(h.result.current.edits["r1|nya:hot"].status).toBe("conflict");
  });

  it("reloadQuietly repeats the open view's load without a loading state", async () => {
    const api = stubApi();
    const h = await setup(api);
    await flush();
    const before = api.get.mock.calls.length;
    act(() => {
      void h.result.current.reloadQuietly();
    });
    expect(h.result.current.loading).toBe(false);
    await flush();
    expect(api.get.mock.calls.length - before).toBe(1);
  });
});
