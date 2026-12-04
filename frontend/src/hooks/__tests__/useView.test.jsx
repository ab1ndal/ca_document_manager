// @vitest-environment jsdom
// useView with a stub api and fake timers: ordering of loads, the single-flight background
// refresh, its silent reload, its errors (never the page's error) and the load-time debounce.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useView, LOAD_REFRESH_AFTER_MS, VIEW_TIMEOUT_MS, VIEW_RETRY_TIMEOUT_MS } from "../useView.js";
import { setViewStore } from "@/lib/viewCache";
import { ApiError, TimeoutError } from "@/lib/api";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const viewData = (tag, extra = {}) => ({ items: [{ id: `${tag}-1`, customIdentifier: "0123" }], review: [], rejected: [], generatedAt: "t", ...extra });

/** api.get answers from `gets` (deferreds, in call order) or `viewData(url)`; api.post from `post`. */
function stubApi({ post } = {}) {
  const gets = [];
  return {
    gets,
    get: vi.fn((url) => {
      const d = gets.shift();
      return d ? d.promise : Promise.resolve(viewData(url));
    }),
    post: vi.fn(post || (async () => ({ done: true, changed: 0, syncedAt: "s" }))),
  };
}

// Let pending promise callbacks (and the state updates they make) run.
const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

const refreshCalls = (api) => api.post.mock.calls.filter(([url]) => url === "/views/refresh").length;

describe("useView", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setViewStore(null); // no view cache: every answer comes from the stub api
  });
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("ignores a stale response that arrives after a newer load", async () => {
    const api = stubApi();
    const first = deferred();
    const second = deferred();
    api.gets.push(first, second);
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));

    act(() => {
      result.current.load("INC 1");
    });
    act(() => {
      result.current.load("INC 2");
    });
    second.resolve(viewData("second"));
    await flush();
    first.resolve(viewData("first"));
    await flush();

    expect(result.current.view).toBe("INC 2");
    expect(result.current.data.items[0].id).toBe("second-1");
  });

  it("runs one refresh at a time: a second call joins the first", async () => {
    const reply = deferred();
    const api = stubApi({ post: () => reply.promise });
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));

    let a;
    let b;
    act(() => {
      a = result.current.refresh();
      b = result.current.refresh();
    });
    expect(a).toBe(b);
    expect(refreshCalls(api)).toBe(1);
    expect(result.current.refreshInfo.checking).toBe(true);

    reply.resolve({ done: true, changed: 0 });
    await flush();
    expect(result.current.refreshInfo.checking).toBe(false);
  });

  it("reloads the view silently when the refresh reports changes", async () => {
    const api = stubApi({ post: async () => ({ done: true, changed: 2 }) });
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));

    await act(async () => {
      await result.current.load("INC 3");
    });
    await flush(); // the load's background refresh, then its reload
    expect(refreshCalls(api)).toBe(1);
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it("a failed refresh never becomes the page's error", async () => {
    const api = stubApi({
      post: async () => {
        throw new ApiError(500, { error: "sync_failed" });
      },
    });
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));

    await act(async () => {
      await result.current.load("INC 3");
    });
    await flush();
    expect(result.current.refreshInfo.result.error).toBe("sync_failed");
    expect(result.current.error).toBeNull();
    expect(result.current.data.items).toHaveLength(1);
    expect(api.get).toHaveBeenCalledTimes(1); // no reload on an error
  });

  it("a view load refreshes only when the last refresh is older than LOAD_REFRESH_AFTER_MS", async () => {
    const api = stubApi();
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));

    await act(async () => {
      await result.current.load("INC 1");
    });
    await flush();
    expect(refreshCalls(api)).toBe(1);

    await act(async () => {
      vi.advanceTimersByTime(LOAD_REFRESH_AFTER_MS - 1000);
      await result.current.load("INC 2");
    });
    await flush();
    expect(refreshCalls(api)).toBe(1); // within the window: skipped

    await act(async () => {
      vi.advanceTimersByTime(2000);
      await result.current.load("INC 3");
    });
    await flush();
    expect(refreshCalls(api)).toBe(2);
  });

  it("confirms a decision with a toast whose Undo clears it through the same decision path", async () => {
    const decided = { id: "INC 3-1", customIdentifier: "0123", decisionVersion: 4 };
    const api = stubApi({
      post: async (url, body) => {
        if (url === "/views/refresh") return { done: true, changed: 0 };
        return body.decision
          ? { row: { ...decided, decision: body.decision }, bucket: "items" }
          : { row: { ...decided, decisionVersion: 5 }, bucket: "review" };
      },
    });
    const onToast = vi.fn();
    const { result } = renderHook(() => useView(api, { projectId: "p1", onToast }));
    await act(async () => {
      await result.current.load("INC 3");
    });
    await flush();

    await act(async () => {
      await result.current.decide(result.current.data.items[0], "accepted");
    });
    const [message, kind, opts] = onToast.mock.calls.at(-1);
    expect(message).toBe("RFI 0123 accepted.");
    expect(kind).toBe("success");
    expect(opts.action.label).toBe("Undo");

    await act(async () => {
      opts.action.onClick();
    });
    await flush();
    const undo = api.post.mock.calls.at(-1);
    expect(undo[0]).toBe("/views/INC%203/decisions");
    expect(undo[1]).toMatchObject({ rfiId: "INC 3-1", decision: null, expectedVersion: 4 });
    expect(onToast.mock.calls.at(-1)[0]).toBe("Decision undone for RFI 0123.");
  });

  it("Undo leaves a newer decision (made since the toast) alone", async () => {
    const decided = { id: "INC 3-1", customIdentifier: "0123", decisionVersion: 4 };
    const api = stubApi({
      post: async (url, body) =>
        url === "/views/refresh"
          ? { done: true, changed: 0 }
          : { row: { ...decided, decision: body.decision }, bucket: "items" },
    });
    const onToast = vi.fn();
    const { result } = renderHook(() => useView(api, { projectId: "p1", onToast }));
    await act(async () => {
      await result.current.load("INC 3");
    });
    await flush();
    await act(async () => {
      await result.current.decide(result.current.data.items[0], "accepted");
    });
    const [, , opts] = onToast.mock.calls.at(-1);
    // a reload brings someone else's newer decision on the same RFI
    api.get.mockImplementation(() =>
      Promise.resolve({ items: [], review: [], generatedAt: "t2",
        rejected: [{ ...decided, decision: "rejected", decisionVersion: 9 }] })
    );
    await act(async () => {
      await result.current.load("INC 3");
    });
    await flush();
    const posts = api.post.mock.calls.length;
    await act(async () => {
      opts.action.onClick();
    });
    await flush();
    expect(api.post.mock.calls.length).toBe(posts); // nothing sent
    expect(onToast.mock.calls.at(-1)[0]).toBe("This RFI's decision changed since; nothing was undone.");
  });

  it("says 'rejected for everyone' for a Reject", async () => {
    const api = stubApi({
      post: async (url, body) =>
        url === "/views/refresh" ? { done: true, changed: 0 } : { row: { id: "INC 3-1", customIdentifier: "0123", decision: body.decision }, bucket: "rejected" },
    });
    const onToast = vi.fn();
    const { result } = renderHook(() => useView(api, { projectId: "p1", onToast }));
    await act(async () => {
      await result.current.load("INC 3");
    });
    await act(async () => {
      await result.current.decide(result.current.data.items[0], "rejected");
    });
    expect(onToast.mock.calls.at(-1)[0]).toBe("RFI 0123 rejected for everyone.");
  });

  it("a first timeout is retried quietly with a longer budget, shown as preparing", async () => {
    const api = stubApi();
    const first = deferred();
    const second = deferred();
    api.gets.push(first, second);
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("INC 3", "", [], "closed");
    });
    first.reject(new TimeoutError(VIEW_TIMEOUT_MS));
    await flush();
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(api.get.mock.calls[0][1].timeoutMs).toBe(VIEW_TIMEOUT_MS);
    expect(api.get.mock.calls[1][1].timeoutMs).toBe(VIEW_RETRY_TIMEOUT_MS);
    expect(api.get.mock.calls[1][0]).toBe(api.get.mock.calls[0][0]);
    expect(result.current.preparing).toBe(true);
    expect(result.current.error).toBeNull();
    second.resolve(viewData("ready"));
    await flush();
    expect(result.current.preparing).toBe(false);
    expect(result.current.error).toBeNull();
    expect(result.current.data.items[0].id).toBe("ready-1");
  });

  it("a second timeout is the page's error", async () => {
    const api = stubApi();
    const first = deferred();
    const second = deferred();
    api.gets.push(first, second);
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("INC 3", "", [], "closed");
    });
    first.reject(new TimeoutError(VIEW_TIMEOUT_MS));
    await flush();
    second.reject(new TimeoutError(VIEW_RETRY_TIMEOUT_MS));
    await flush();
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(result.current.error).toBeInstanceOf(TimeoutError);
    expect(result.current.preparing).toBe(false);
  });

  it("a load superseded while its first try times out is never retried", async () => {
    const api = stubApi();
    const first = deferred();
    api.gets.push(first);
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("INC 3", "", [], "closed");
    });
    act(() => {
      result.current.load("INC 3", "", [], "all"); // the user moved on (aborts the first)
    });
    first.reject(new TimeoutError(VIEW_TIMEOUT_MS));
    await flush();
    expect(api.get).toHaveBeenCalledTimes(2); // the two loads, no retry of the first
    expect(result.current.preparing).toBe(false);
    expect(result.current.error).toBeNull();
  });

  it("other errors are not retried", async () => {
    const api = stubApi();
    const first = deferred();
    api.gets.push(first);
    const { result } = renderHook(() => useView(api, { projectId: "p1" }));
    act(() => {
      result.current.load("INC 3", "", [], "closed");
    });
    first.reject(new ApiError(500, { error: "boom" }));
    await flush();
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(result.current.error).toBeInstanceOf(ApiError);
  });
});
