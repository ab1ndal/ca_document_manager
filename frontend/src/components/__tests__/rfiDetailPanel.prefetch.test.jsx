// @vitest-environment jsdom
// Previous / Next in the detail panel: neighbours are read ahead once the open RFI has loaded,
// a step shows the read-ahead copy at once, and the fresh read still runs and replaces it.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import RFIDetailPanel from "../RFIDetailPanel.jsx";
import { PREFETCH_DELAY_MS } from "@/hooks/useDetailPrefetch";

const LIST = [{ id: "a" }, { id: "b" }, { id: "c" }];
const detailOf = (id, title) => ({ rfi: { id, title, customIdentifier: id.toUpperCase() } });

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** api.get: each call gets its own deferred, kept by url in call order. */
function stubApi() {
  const calls = [];
  return {
    calls,
    get: vi.fn((url, opts) => {
      const d = deferred();
      calls.push({ url, signal: opts?.signal, ...d });
      return d.promise;
    }),
    urls: () => calls.map((c) => c.url),
    last: (url) => calls.filter((c) => c.url === url).at(-1),
  };
}

const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

function panel(api, rfiId, openSeq, open = true) {
  return (
    <RFIDetailPanel open={open} rfiId={rfiId} openSeq={openSeq} list={LIST} api={api}
      onNavigate={() => {}} onClose={() => {}} />
  );
}

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("RFIDetailPanel prefetch", () => {
  it("shows the read-ahead copy on a step, then the fresh detail", async () => {
    vi.useFakeTimers();
    const api = stubApi();
    const { rerender } = render(panel(api, "b", 0));
    expect(api.urls()).toEqual(["/rfis/b"]);
    vi.advanceTimersByTime(PREFETCH_DELAY_MS * 2);
    expect(api.urls()).toEqual(["/rfis/b"]); // nothing read ahead before the open RFI loaded

    api.last("/rfis/b").resolve(detailOf("b", "Beam pocket"));
    await flush();
    act(() => vi.advanceTimersByTime(PREFETCH_DELAY_MS));
    expect(api.urls()).toEqual(["/rfis/b", "/rfis/a", "/rfis/c"]);
    api.last("/rfis/a").resolve(detailOf("a", "Anchor bolts"));
    api.last("/rfis/c").resolve(detailOf("c", "Curtain wall (cached)"));
    await flush();

    rerender(panel(api, "c", 1)); // Next
    expect(screen.getByRole("heading", { name: "Curtain wall (cached)" })).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();
    expect(api.urls().at(-1)).toBe("/rfis/c"); // fresh read still runs

    api.last("/rfis/c").resolve(detailOf("c", "Curtain wall"));
    await flush();
    expect(screen.getByRole("heading", { name: "Curtain wall" })).toBeTruthy();
  });

  it("a step aborts read-aheads in flight; a failed read-ahead shows no error", async () => {
    vi.useFakeTimers();
    const api = stubApi();
    const { rerender } = render(panel(api, "b", 0));
    api.last("/rfis/b").resolve(detailOf("b", "Beam pocket"));
    await flush();
    act(() => vi.advanceTimersByTime(PREFETCH_DELAY_MS));
    const ahead = api.calls.slice(1);
    api.last("/rfis/a").reject(new Error("boom"));
    await flush();
    expect(screen.queryByRole("alert")).toBeNull();

    rerender(panel(api, "a", 1)); // Previous: no copy held, so loading as before
    expect(ahead.every((c) => c.signal.aborted)).toBe(true);
    expect(screen.getByRole("progressbar")).toBeTruthy();
  });

  it("closing the panel forgets the read-ahead copies", async () => {
    vi.useFakeTimers();
    const api = stubApi();
    const { rerender } = render(panel(api, "b", 0));
    api.last("/rfis/b").resolve(detailOf("b", "Beam pocket"));
    await flush();
    act(() => vi.advanceTimersByTime(PREFETCH_DELAY_MS));
    api.last("/rfis/c").resolve(detailOf("c", "Curtain wall"));
    await flush();

    rerender(panel(api, "b", 0, false));
    rerender(panel(api, "c", 2));
    expect(screen.queryByRole("heading", { name: "Curtain wall" })).toBeNull();
    expect(screen.getByRole("progressbar")).toBeTruthy();
  });
});
