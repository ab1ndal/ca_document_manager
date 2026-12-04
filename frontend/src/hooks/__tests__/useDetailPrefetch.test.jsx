// @vitest-environment jsdom
// Detail panel prefetch: the bounded cache, and the neighbour reads (only after a fresh detail,
// debounced, abortable, silent on failure, cleared on close / project change).
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import {
  DETAIL_CACHE_MAX, PREFETCH_DELAY_MS, createDetailCache, useDetailCache, useNeighbourPrefetch,
} from "../useDetailPrefetch.js";

const path = (id) => `/rfis/${id}`;
const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

function stubApi(answer = (url) => Promise.resolve({ rfi: { id: url.slice(6) } })) {
  const signals = [];
  return {
    signals,
    get: vi.fn((url, opts) => {
      signals.push(opts.signal);
      return answer(url, opts);
    }),
  };
}

function setup(initial) {
  return renderHook((p) => {
    const cache = useDetailCache(p.api, p.open);
    useNeighbourPrefetch(cache, { path, timeoutMs: 8000, ...p });
    return cache;
  }, { initialProps: initial });
}

afterEach(() => vi.useRealTimers());

describe("createDetailCache", () => {
  it("keeps at most DETAIL_CACHE_MAX entries, dropping the least recently set", () => {
    const c = createDetailCache();
    for (let i = 0; i <= DETAIL_CACHE_MAX; i++) c.set(`r${i}`, { i });
    expect(c.size).toBe(DETAIL_CACHE_MAX);
    expect(c.get("r0")).toBeNull();
    c.set("r1", { i: 1, again: true }); // refreshed: now the newest
    c.set("x", {});
    expect(c.get("r1")).toEqual({ i: 1, again: true });
    expect(c.get("r2")).toBeNull();
  });

  it("ignores empty ids and details", () => {
    const c = createDetailCache();
    c.set(null, {});
    c.set("a", null);
    expect(c.size).toBe(0);
  });
});

describe("useNeighbourPrefetch", () => {
  it("reads nothing until the detail has loaded, then prev and next after the debounce", async () => {
    vi.useFakeTimers();
    const api = stubApi();
    const { result, rerender } = setup({ api, open: true, ready: false, prevId: "p", nextId: "n" });
    vi.advanceTimersByTime(PREFETCH_DELAY_MS * 3);
    expect(api.get).not.toHaveBeenCalled();

    rerender({ api, open: true, ready: true, prevId: "p", nextId: "n" });
    vi.advanceTimersByTime(PREFETCH_DELAY_MS - 1);
    expect(api.get).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(api.get.mock.calls.map(([url]) => url)).toEqual(["/rfis/p", "/rfis/n"]);
    await flush();
    expect(result.current.get("p")).toEqual({ rfi: { id: "p" } });
    expect(result.current.get("n")).toEqual({ rfi: { id: "n" } });
  });

  it("skips held neighbours and the missing end of the list", async () => {
    vi.useFakeTimers();
    const api = stubApi();
    const { result, rerender } = setup({ api, open: true, ready: false, prevId: null, nextId: "n" });
    result.current.set("n", { held: true });
    rerender({ api, open: true, ready: true, prevId: null, nextId: "n" });
    vi.advanceTimersByTime(PREFETCH_DELAY_MS);
    expect(api.get).not.toHaveBeenCalled();
  });

  it("a quick step cancels the pending reads and aborts those in flight", () => {
    vi.useFakeTimers();
    const api = stubApi(() => new Promise(() => {}));
    const { rerender } = setup({ api, open: true, ready: true, prevId: "a", nextId: "b" });
    vi.advanceTimersByTime(PREFETCH_DELAY_MS);
    expect(api.get).toHaveBeenCalledTimes(2);
    rerender({ api, open: true, ready: false, prevId: "b", nextId: "c" }); // stepped
    expect(api.signals.every((s) => s.aborted)).toBe(true);
    vi.advanceTimersByTime(PREFETCH_DELAY_MS * 3);
    expect(api.get).toHaveBeenCalledTimes(2); // not ready yet: nothing more
  });

  it("a failed prefetch is a silent miss", async () => {
    vi.useFakeTimers();
    const api = stubApi(() => Promise.reject(new Error("boom")));
    const { result } = setup({ api, open: true, ready: true, prevId: "p", nextId: null });
    vi.advanceTimersByTime(PREFETCH_DELAY_MS);
    await flush();
    expect(result.current.get("p")).toBeNull();
  });

  it("empties the cache when the panel closes or the project changes", () => {
    const api = stubApi();
    const { result, rerender } = setup({ api, open: true, ready: false });
    result.current.set("a", {});
    rerender({ api, open: false, ready: false });
    expect(result.current.size).toBe(0);
    result.current.set("b", {});
    rerender({ api: stubApi(), open: false, ready: false });
    expect(result.current.size).toBe(0);
  });
});
