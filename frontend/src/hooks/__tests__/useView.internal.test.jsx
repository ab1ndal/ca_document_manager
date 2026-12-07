// @vitest-environment jsdom
// useView.setInternal: base version, conflict / not-in-view / network handling, internalStamp reloads.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useView } from "../useView.js";
import { setViewStore } from "@/lib/viewCache";
import { ApiError, ConflictError } from "@/lib/api";

const HOT = { id: "hot", key: "nya:hot", name: "Hot", type: "text" };
const rows = (extra = {}) => ({
  items: [{ id: "r1", customIdentifier: "05221", "nya:hot": "x", _internal: { "nya:hot": 4 } }, { id: "r2", customIdentifier: "05222" }],
  review: [],
  rejected: [],
  generatedAt: "t",
  internalStamp: "s1",
  ...extra,
});

function stubApi({ put, data = rows, refresh } = {}) {
  return {
    get: vi.fn(async () => data()),
    post: vi.fn(refresh || (async () => ({ done: true, changed: 0, syncedAt: "s", internalStamp: "s1" }))),
    put: vi.fn(put || (async (_url, body) => ({ value: body.value, version: 5, updatedBy: "Me" }))),
  };
}
const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});
const conflict = (body) => Object.assign(new ConflictError("conflict"), { status: 409, body });

async function setup(api, onToast = vi.fn()) {
  const hook = renderHook(() => useView(api, { projectId: "p1", onToast }));
  act(() => {
    hook.result.current.load("v1", "", ["nya:hot"]);
  });
  await flush();
  return hook;
}

describe("useView.setInternal", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setViewStore(null);
  });
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("sends the row's version and settles the value", async () => {
    const api = stubApi();
    const { result } = await setup(api);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], HOT, "  y ");
    });
    expect(api.put.mock.calls[0][1]).toEqual({ rfiId: "r1", columnId: "hot", value: "y", expectedVersion: 4 });
    expect(result.current.data.items[0]["nya:hot"]).toBe("y");
    expect(result.current.data.items[0]._internal["nya:hot"]).toBe(5);
    expect(result.current.edits).toEqual({});
  });

  it("uses the passed base version when the row has no stored cell", async () => {
    const api = stubApi();
    const { result } = await setup(api);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[1], HOT, "y", { baseVersion: 7 });
    });
    expect(api.put.mock.calls[0][1].expectedVersion).toBe(7);
  });

  it("keeps the editor's base version when a refresh brought a newer one (detail draft)", async () => {
    let version = 4;
    const api = stubApi({ data: () => rows({ items: [{ id: "r1", customIdentifier: "05221", "nya:hot": "x", _internal: { "nya:hot": version } }] }) });
    const { result } = await setup(api);
    version = 8;
    act(() => {
      result.current.load("v1", "", ["nya:hot"], { silent: true });
    });
    await flush();
    expect(result.current.data.items[0]._internal["nya:hot"]).toBe(8);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], HOT, "y", { baseVersion: 7 });
    });
    expect(api.put.mock.calls[0][1].expectedVersion).toBe(7);
  });

  it("a grid editor's row (read when the editor opened) wins over a newer table row", async () => {
    let version = 4;
    const api = stubApi({ data: () => rows({ items: [{ id: "r1", customIdentifier: "05221", "nya:hot": "x", _internal: { "nya:hot": version } }] }) });
    const { result } = await setup(api);
    const opened = result.current.data.items[0];
    version = 8;
    act(() => {
      result.current.load("v1", "", ["nya:hot"], { silent: true });
    });
    await flush();
    await act(async () => {
      await result.current.setInternal(opened, HOT, "y");
    });
    expect(api.put.mock.calls[0][1].expectedVersion).toBe(4);
  });

  it("serializes saves on one cell: the second waits and builds on the first's version", async () => {
    let releaseFirst;
    const put = vi.fn()
      .mockImplementationOnce((_u, body) => new Promise((r) => { releaseFirst = () => r({ value: body.value, version: 5 }); }))
      .mockImplementation(async (_u, body) => ({ value: body.value, version: 6 }));
    const { result } = await setup(stubApi({ put }));
    let first, second;
    act(() => {
      first = result.current.setInternal(result.current.data.items[0], HOT, "one");
    });
    act(() => {
      second = result.current.setInternal(result.current.data.items[0], HOT, "two");
    });
    await flush();
    expect(put).toHaveBeenCalledTimes(1);
    expect(result.current.edits["r1|nya:hot"]).toMatchObject({ value: "two", status: "saving" });
    await act(async () => {
      releaseFirst();
      await first;
    });
    await act(async () => {
      await second;
    });
    expect(put.mock.calls[1][1]).toMatchObject({ value: "two", expectedVersion: 5 });
    expect(result.current.edits).toEqual({});
    expect(result.current.data.items[0]["nya:hot"]).toBe("two");
  });

  it("waitForSaves resolves once every in-flight save settled", async () => {
    let release;
    const put = vi.fn((_u, body) => new Promise((r) => { release = () => r({ value: body.value, version: 5 }); }));
    const { result } = await setup(stubApi({ put }));
    act(() => {
      void result.current.setInternal(result.current.data.items[0], HOT, "one");
    });
    let done = false;
    let waiting;
    act(() => {
      waiting = result.current.waitForSaves().then(() => { done = true; });
    });
    await flush();
    expect(done).toBe(false);
    await act(async () => {
      release();
      await waiting;
    });
    expect(done).toBe(true);
  });

  it("conflict keeps my value and shows theirs; Use mine re-sends against their version", async () => {
    const put = vi.fn().mockRejectedValueOnce(conflict({ error: "conflict", value: "z", version: 9, updatedBy: "Eleanor Siow" }));
    put.mockImplementation(async (_u, body) => ({ value: body.value, version: 10 }));
    const toast = vi.fn();
    const { result } = await setup(stubApi({ put }), toast);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], HOT, "mine");
    });
    expect(result.current.data.items[0]["nya:hot"]).toBe("z");
    expect(result.current.edits["r1|nya:hot"]).toMatchObject({ value: "mine", status: "conflict" });
    expect(toast.mock.calls.at(-1)[0]).toContain("Eleanor Siow changed Hot");
    await act(async () => {
      await result.current.retryInternal("r1", HOT);
    });
    expect(put.mock.calls[1][1]).toMatchObject({ value: "mine", expectedVersion: 9 });
    expect(result.current.edits).toEqual({});
  });

  it("not_in_view keeps the edit as failed, leaves the row, reloads quietly", async () => {
    const put = vi.fn().mockRejectedValue(conflict({ error: "not_in_view" }));
    const api = stubApi({ put });
    const toast = vi.fn();
    const { result } = await setup(api, toast);
    const gets = api.get.mock.calls.length;
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], HOT, "y");
    });
    await flush();
    expect(result.current.edits["r1|nya:hot"]).toMatchObject({ value: "y", status: "failed" });
    expect(result.current.data.items[0]._internal["nya:hot"]).toBe(4);
    expect(toast.mock.calls.at(-1)[0]).toBe("This RFI is no longer in this view.");
    expect(api.get.mock.calls.length).toBe(gets + 1);
  });

  it("a network error keeps the typed value with a Retry toast", async () => {
    const put = vi.fn().mockRejectedValue(new ApiError(0, null));
    const toast = vi.fn();
    const { result } = await setup(stubApi({ put }), toast);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], HOT, "y");
    });
    expect(result.current.edits["r1|nya:hot"]).toMatchObject({ value: "y", status: "failed" });
    const [msg, kind, opts] = toast.mock.calls.at(-1);
    expect(msg).toBe("Couldn't save Hot for RFI 05221.");
    expect(kind).toBe("error");
    expect(opts.action.label).toBe("Retry");
  });

  it("an invalid value sends nothing", async () => {
    const api = stubApi();
    const { result } = await setup(api);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], { ...HOT, type: "number" }, "abc");
    });
    expect(api.put).not.toHaveBeenCalled();
  });
});

describe("useView internalStamp refresh", () => {
  beforeEach(() => setViewStore(null));
  afterEach(() => setViewStore(undefined));

  it("reloads when the stamp differs (any order), not when equal", async () => {
    let stamp = "s1";
    const api = stubApi({ refresh: async () => ({ changed: 0, internalStamp: stamp }) });
    const { result } = await setup(api);
    const n = api.get.mock.calls.length;
    await act(async () => {
      await result.current.refresh();
    });
    expect(api.get.mock.calls.length).toBe(n);
    stamp = "a0"; // "older-looking": no ordering
    await act(async () => {
      await result.current.refresh();
    });
    await flush();
    expect(api.get.mock.calls.length).toBe(n + 1);
  });

  it("a missing payload stamp reloads once, then not again", async () => {
    const api = stubApi({ data: () => rows({ internalStamp: null }), refresh: async () => ({ changed: 0, internalStamp: "s1" }) });
    const { result } = await setup(api);
    for (let i = 0; i < 3; i++) {
      await act(async () => {
        await result.current.refresh();
      });
      await flush();
    }
    // the first load + one quiet reload (the load's own refresh may be the one), never more
    expect(api.get.mock.calls.length).toBe(2);
  });

  it("a view without nya columns never reloads for the stamp", async () => {
    const api = stubApi({ data: () => rows({ internalStamp: null }), refresh: async () => ({ changed: 0, internalStamp: "zz" }) });
    const hook = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      hook.result.current.load("v1", "", ["title"]);
    });
    await flush();
    const n = api.get.mock.calls.length;
    await act(async () => {
      await hook.result.current.refresh();
    });
    expect(api.get.mock.calls.length).toBe(n);
  });
});

describe("useView cached copy after a save", () => {
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("writes the saved value through to the cached copy", async () => {
    vi.useFakeTimers();
    const saved = new Map();
    setViewStore({
      get: async (k) => saved.get(k) ?? null,
      save: async (k, data) => saved.set(k, data),
      listMeta: async () => [],
      remove: async () => {},
    });
    const api = stubApi();
    const { result } = await setup(api);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], HOT, "y");
    });
    await act(async () => {
      vi.advanceTimersByTime(600);
    });
    await flush();
    const last = [...saved.values()].at(-1);
    expect(last.items[0]["nya:hot"]).toBe("y");
    expect(last.items[0]._internal["nya:hot"]).toBe(5);
  });
});
