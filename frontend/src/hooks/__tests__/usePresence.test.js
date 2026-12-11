// @vitest-environment jsdom
// usePresence: this tab's position in the view (spec 2026-12-11-live-presence-design.md,
// "Browser -> server"): throttled sends, heartbeat while visible and live, re-send after every
// hello, leave on view change and pagehide.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { usePresence } from "../usePresence.js";
import { PRESENCE_HEARTBEAT_MS, PRESENCE_THROTTLE_MS } from "@/lib/presence";

const SESSION = "s".repeat(32);

function setup(extra = {}) {
  const send = vi.fn(() => Promise.resolve(null));
  const doc = Object.assign(new EventTarget(), { hidden: false });
  const win = new EventTarget();
  const props = { api: { id: "api" }, viewId: "v1", session: SESSION, status: "live", helloSeq: 1, send, doc, win, ...extra };
  const hook = renderHook((p) => usePresence(p), { initialProps: props });
  const set = (more) => {
    Object.assign(props, more);
    hook.rerender({ ...props });
  };
  const bodies = () => send.mock.calls.map((c) => c[2]);
  return { ...hook, send, doc, win, set, bodies, props };
}

const at = (item, column = "title") => ({ item, label: `L-${item}`, column });

describe("usePresence", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("sends the position at once when live (in the view, no cell)", () => {
    const h = setup();
    expect(h.bodies()).toEqual([{ session: SESSION, item: null, label: null, column: null, where: "table" }]);
    expect(h.send.mock.calls[0][1]).toBe("v1");
  });

  it("sends nothing while the stream is not live", () => {
    const h = setup({ status: "connecting", helloSeq: 0 });
    act(() => h.result.current.setTable(at("r1")));
    act(() => vi.advanceTimersByTime(PRESENCE_HEARTBEAT_MS * 2));
    expect(h.send).not.toHaveBeenCalled();
  });

  it("throttles to one send per 250 ms; the trailing send carries the latest", () => {
    const h = setup();
    act(() => vi.advanceTimersByTime(PRESENCE_THROTTLE_MS));
    h.send.mockClear();
    act(() => {
      h.result.current.setTable(at("r1"));
      h.result.current.setTable(at("r2"));
      h.result.current.setTable(at("r3"));
    });
    expect(h.bodies().map((b) => b.item)).toEqual(["r1"]);
    act(() => vi.advanceTimersByTime(PRESENCE_THROTTLE_MS - 1));
    expect(h.send).toHaveBeenCalledTimes(1);
    act(() => vi.advanceTimersByTime(1));
    expect(h.bodies().map((b) => b.item)).toEqual(["r1", "r3"]);
    expect(h.bodies()[1]).toEqual({ session: SESSION, item: "r3", label: "L-r3", column: "title", where: "table" });
  });

  it("the same position again is not re-sent", () => {
    const h = setup();
    act(() => vi.advanceTimersByTime(1000));
    act(() => h.result.current.setTable(at("r1")));
    act(() => vi.advanceTimersByTime(1000));
    act(() => h.result.current.setTable(at("r1")));
    act(() => vi.advanceTimersByTime(1000));
    expect(h.bodies().filter((b) => b.item === "r1")).toHaveLength(1);
  });

  it("heartbeat every 10 s while visible; none while hidden; at once when shown again", () => {
    const h = setup();
    h.send.mockClear();
    act(() => vi.advanceTimersByTime(PRESENCE_HEARTBEAT_MS));
    expect(h.send).toHaveBeenCalledTimes(1);
    h.doc.hidden = true;
    act(() => h.doc.dispatchEvent(new Event("visibilitychange")));
    act(() => vi.advanceTimersByTime(PRESENCE_HEARTBEAT_MS * 3));
    expect(h.send).toHaveBeenCalledTimes(1);
    h.doc.hidden = false;
    act(() => h.doc.dispatchEvent(new Event("visibilitychange")));
    act(() => vi.advanceTimersByTime(PRESENCE_THROTTLE_MS));
    expect(h.send).toHaveBeenCalledTimes(2);
  });

  it("re-sends after every hello", () => {
    const h = setup();
    act(() => h.result.current.setTable(at("r1")));
    act(() => vi.advanceTimersByTime(1000));
    h.send.mockClear();
    h.set({ status: "reconnecting" });
    h.set({ status: "live", helloSeq: 2 });
    act(() => vi.advanceTimersByTime(PRESENCE_THROTTLE_MS));
    expect(h.bodies().map((b) => b.item)).toEqual(["r1"]);
  });

  it("the open detail panel wins over the table; closing it goes back to the cell", () => {
    const h = setup();
    act(() => h.result.current.setTable(at("r1")));
    act(() => vi.advanceTimersByTime(1000));
    act(() => h.result.current.setPanel({ item: "r7", label: "06090" }));
    act(() => vi.advanceTimersByTime(1000));
    expect(h.bodies().at(-1)).toEqual({ session: SESSION, item: "r7", label: "06090", column: null, where: "panel" });
    act(() => h.result.current.setPanel(null));
    act(() => vi.advanceTimersByTime(1000));
    expect(h.bodies().at(-1)).toMatchObject({ item: "r1", column: "title", where: "table" });
  });

  it("pagehide: one leave with keepalive and the cached token", () => {
    const h = setup();
    h.send.mockClear();
    act(() => h.win.dispatchEvent(new Event("pagehide")));
    expect(h.bodies()).toEqual([{ session: SESSION, leave: true }]);
    expect(h.send.mock.calls[0][3]).toMatchObject({ keepalive: true, fireAndForget: true, cachedToken: true });
  });

  it("a view change leaves the old view and starts over in the new one", () => {
    const h = setup();
    act(() => h.result.current.setTable(at("r1")));
    act(() => vi.advanceTimersByTime(1000));
    h.send.mockClear();
    h.set({ viewId: "v2", status: "connecting", helloSeq: 1 });
    expect(h.send.mock.calls.map((c) => [c[1], c[2]])).toEqual([["v1", { session: SESSION, leave: true }]]);
    h.set({ status: "live", helloSeq: 2 });
    act(() => vi.advanceTimersByTime(PRESENCE_THROTTLE_MS));
    // the old cell is not carried into the new view
    expect(h.send.mock.calls.at(-1)[1]).toBe("v2");
    expect(h.bodies().at(-1)).toMatchObject({ item: null, where: "table" });
  });

  it("a new session (same tab, same view) leaves the old one and keeps the position", () => {
    const h = setup();
    act(() => h.result.current.setPanel({ item: "r7", label: "06090" }));
    act(() => vi.advanceTimersByTime(1000));
    h.send.mockClear();
    const NEXT = "t".repeat(32);
    h.set({ session: NEXT, status: "connecting" });
    expect(h.bodies()).toEqual([{ session: SESSION, leave: true }]);
    h.set({ status: "live", helloSeq: 2 });
    act(() => vi.advanceTimersByTime(PRESENCE_THROTTLE_MS));
    expect(h.bodies().at(-1)).toEqual({ session: NEXT, item: "r7", label: "06090", column: null, where: "panel" });
  });

  it("a failed send never throws", async () => {
    const failing = vi.fn(() => Promise.reject(new Error("503")));
    const h = setup({ send: failing });
    act(() => h.result.current.setTable(at("r1")));
    await act(async () => vi.advanceTimersByTime(1000));
    expect(failing).toHaveBeenCalledTimes(2);
  });

  it("unmount: a leave, no more timers", () => {
    const h = setup();
    h.send.mockClear();
    h.unmount();
    expect(h.bodies()).toEqual([{ session: SESSION, leave: true }]);
    act(() => vi.advanceTimersByTime(PRESENCE_HEARTBEAT_MS * 2));
    expect(h.send).toHaveBeenCalledTimes(1);
  });
});
