// @vitest-environment jsdom
// useView's view-load reports: one per non-silent load of the current request, never for
// silent reloads or aborted loads; Server-Timing of the final attempt; cached copy shown first.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

vi.mock("@/lib/telemetry", async (orig) => ({
  ...(await orig()),
  reportViewLoad: vi.fn(),
  trackViewLoad: vi.fn(() => vi.fn()),
}));

import { useView, VIEW_TIMEOUT_MS } from "../useView.js";
import { setViewStore } from "@/lib/viewCache";
import { TimeoutError } from "@/lib/api";
import { reportViewLoad, trackViewLoad } from "@/lib/telemetry";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const viewData = (tag) => ({ items: [{ id: `${tag}-1` }], review: [], rejected: [], generatedAt: "t" });
const timingRes = (value) => ({ headers: new Headers({ "Server-Timing": value }) });

const flush = () => act(async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
});

describe("useView telemetry", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    reportViewLoad.mockClear();
    trackViewLoad.mockClear();
  });
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("reports view_load ok with ms, serverMs, totalMs and cachedFirst", async () => {
    setViewStore({ get: vi.fn(async () => viewData("cached")), set: vi.fn(async () => {}), delete: vi.fn(async () => {}) });
    const answer = deferred();
    const api = {
      get: vi.fn((url, opts) => answer.promise.then((d) => {
        opts.onResponse(timingRes("view;dur=412.0, total;dur=440.3"));
        return d;
      })),
      post: vi.fn(async () => ({ done: true, changed: 0 })),
    };
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("v1", "", [], "closed");
    });
    await flush(); // the cached copy shows first
    answer.resolve(viewData("server"));
    await flush();
    expect(trackViewLoad).toHaveBeenCalledTimes(1);
    expect(reportViewLoad).toHaveBeenCalledTimes(1);
    const ev = reportViewLoad.mock.calls[0][0];
    expect(ev).toMatchObject({ projectId: "p1", serverMs: 412, totalMs: 440.3, outcome: "ok", retried: false, cachedFirst: true, group: "closed" });
    expect(typeof ev.ms).toBe("number");
  });

  it("reports retried timeout path once (outcome ok, retried true)", async () => {
    setViewStore(null);
    const first = deferred();
    const second = deferred();
    const answers = [first, second];
    const api = {
      get: vi.fn((url, opts) => answers.shift().promise.then((d) => {
        opts.onResponse(timingRes("view;dur=9000"));
        return d;
      })),
      post: vi.fn(async () => ({ done: true, changed: 0 })),
    };
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("v1");
    });
    first.reject(new TimeoutError(VIEW_TIMEOUT_MS));
    await flush();
    second.resolve(viewData("s"));
    await flush();
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(reportViewLoad).toHaveBeenCalledTimes(1);
    expect(reportViewLoad.mock.calls[0][0]).toMatchObject({ outcome: "ok", retried: true, cachedFirst: false, serverMs: 9000, group: "with_nya" });
  });

  it("does not report silent reloads or aborted loads", async () => {
    setViewStore(null);
    const first = deferred();
    const answers = [first];
    const api = {
      get: vi.fn((url, opts) => {
        const d = answers.shift();
        if (!d) return Promise.resolve(viewData("x"));
        return new Promise((res, rej) => {
          opts.signal.addEventListener("abort", () => rej(Object.assign(new Error("Aborted"), { name: "AbortError" })));
          d.promise.then(res, rej);
        });
      }),
      // the background refresh says something changed -> a silent reload
      post: vi.fn(async () => ({ done: true, changed: 1 })),
    };
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("v1"); // aborted by the next load
    });
    act(() => {
      result.current.load("v2");
    });
    await flush();
    await flush();
    // v2's own load is reported; the aborted v1 and the silent reload after the refresh are not
    expect(api.get.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(reportViewLoad).toHaveBeenCalledTimes(1);
    expect(trackViewLoad).toHaveBeenCalledTimes(2);
  });

  it("reports a failed load with its outcome", async () => {
    setViewStore(null);
    const api = {
      get: vi.fn(async () => {
        throw new TimeoutError(VIEW_TIMEOUT_MS);
      }),
      post: vi.fn(async () => ({ done: true, changed: 0 })),
    };
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("v1");
    });
    await flush();
    expect(reportViewLoad).toHaveBeenCalledTimes(1);
    expect(reportViewLoad.mock.calls[0][0]).toMatchObject({ outcome: "timeout", retried: true });
  });
});
