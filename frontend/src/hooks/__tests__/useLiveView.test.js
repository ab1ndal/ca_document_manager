// @vitest-environment jsdom
// useLiveView: one stream per (project, view), opened with the rows' read time; live cells,
// locks, the saved-unlock guard (council C3), columns / resync reloads and the coverage that
// lets useView adopt a moved stamp (council C2).
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { coverageOf, useLiveView } from "../useLiveView.js";
import { lockFor } from "@/lib/cellLocks";

const READ_1 = "2026-12-06T10:00:00+00:00";
const READ_2 = "2026-12-06T10:05:00.250000+00:00";
const SESSION = "a".repeat(32);
const rows = (version = 4) => ({
  items: [{ id: "r1", "nya:hot": "x", _internal: { "nya:hot": version } }],
  review: [],
  rejected: [],
});
const lock = (extra = {}) => ({ columnId: "hot", itemId: "r1", name: "Maria Lopez", you: false, otherTab: false, ttlMs: 20000, lockId: "k1", ...extra });

function fakeOpen() {
  const streams = [];
  const open = vi.fn((opts) => {
    const s = { opts, cursor: opts.since ?? null, closed: false };
    s.handle = {
      close: vi.fn(() => {
        s.closed = true;
      }),
      setCursor: vi.fn((c) => {
        s.cursor = c;
      }),
      cursor: () => s.cursor,
    };
    s.emit = (type, data) => act(() => {
      const f = { hello: "now", cells: "until", tick: "now" }[type];
      if (f && data?.[f]) s.cursor = data[f];
      opts.onEvent({ type, data });
    });
    s.status = (st) => act(() => opts.onStatus(st));
    streams.push(s);
    return s.handle;
  });
  return { open, streams, last: () => streams.at(-1) };
}

const api = { url: (p) => `https://api.test/api/projects/p1${p}`, getToken: vi.fn(async () => "tok") };

function setup(extra = {}) {
  const f = fakeOpen();
  const props = {
    api,
    projectId: "p1",
    viewId: "v1",
    session: SESSION,
    dispatch: vi.fn(),
    readAt: READ_1,
    data: rows(),
    onColumns: vi.fn(),
    onResync: vi.fn(),
    onReload: vi.fn(),
    onUnlock: vi.fn(),
    onBadSession: vi.fn(),
    openStream: f.open,
    random: () => 0.5,
    ...extra,
  };
  const hook = renderHook((p) => useLiveView(p), { initialProps: props });
  const set = (more) => {
    Object.assign(props, more);
    hook.rerender({ ...props });
  };
  return { ...hook, f, props, set };
}

async function goLive(s, hello = {}) {
  s.status("live");
  const h = { now: READ_1, session: SESSION, locks: [], liveOff: false, columns: ["hot"], columnsStamp: "c1", coveredFrom: READ_1, ...hello };
  s.emit("hello", h);
  if (h.coveredFrom != null) s.emit("cells", { cells: [], until: h.now }); // the catch-up
}

describe("useLiveView", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("opens no stream before the rows have a read time; the first connect sends it as since", () => {
    const h = setup({ readAt: null });
    expect(h.f.open).not.toHaveBeenCalled();
    expect(h.result.current.status).toBe("idle");
    h.set({ readAt: READ_1 });
    expect(h.f.open).toHaveBeenCalledTimes(1);
    const { opts } = h.f.last();
    expect(opts.since).toBe(READ_1);
    expect(opts.url()).toBe(`https://api.test/api/projects/p1/views/v1/live?session=${SESSION}`);
  });

  it("one stream per view: a group switch (no read time for a moment) keeps it, a view switch reopens", () => {
    const h = setup();
    h.set({ readAt: null, data: null });
    h.set({ readAt: READ_2, data: rows() });
    expect(h.f.open).toHaveBeenCalledTimes(1);
    h.set({ viewId: "v2", readAt: null, data: null });
    expect(h.f.streams[0].closed).toBe(true);
    h.set({ readAt: READ_2, data: rows() });
    expect(h.f.open).toHaveBeenCalledTimes(2);
    expect(h.f.last().opts.since).toBe(READ_2);
    expect(h.f.last().opts.url()).toContain("/views/v2/live");
  });

  it("a view without NYA columns opens presence-only once its rows are loaded (no since)", () => {
    const h = setup({ readAt: null, rowsLoaded: false });
    expect(h.f.open).not.toHaveBeenCalled();
    h.set({ rowsLoaded: true });
    expect(h.f.open).toHaveBeenCalledTimes(1);
    expect(h.f.last().opts.since).toBeNull();
  });

  it("presence: entries, leave and snapshot; every hello clears it and counts", async () => {
    const h = setup();
    expect(h.result.current.presence).toEqual({});
    expect(h.result.current.helloSeq).toBe(0);
    const s = h.f.last();
    await goLive(s);
    expect(h.result.current.helloSeq).toBe(1);
    const e = { key: "k".repeat(16), person: "0000000a", name: "Ana", item: "r1", label: "1", column: "title", where: "table", otherTab: false };
    s.emit("presence", { entries: [e] });
    expect(Object.keys(h.result.current.presence)).toEqual([e.key]);
    s.emit("presence", { entries: [{ key: e.key, leave: true }] });
    expect(h.result.current.presence).toEqual({});
    s.emit("presence", { entries: [e], snapshot: true });
    expect(Object.keys(h.result.current.presence)).toEqual([e.key]);
    await goLive(s);
    expect(h.result.current.presence).toEqual({});
    expect(h.result.current.helloSeq).toBe(2);
    h.set({ viewId: "v2", readAt: null, data: null });
    expect(h.result.current.presence).toEqual({});
  });

  it("closes on unmount", () => {
    const h = setup();
    h.unmount();
    expect(h.f.streams[0].closed).toBe(true);
  });

  it("cells go to the reducer as one batch for this view", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s);
    const cells = [{ columnId: "hot", key: "nya:hot", itemId: "r1", value: "y", version: 5 }];
    s.emit("cells", { cells, until: READ_2 });
    expect(h.props.dispatch).toHaveBeenCalledWith(expect.objectContaining({ type: "live/cells", cells, view: "v1" }));
  });

  it("keeps the locks: hello snapshot, lock, unlock, locks snapshot, prune by TTL", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { locks: [lock()] });
    expect(lockFor(h.result.current.locks, "r1", "nya:hot", Date.now()).name).toBe("Maria Lopez");
    s.emit("lock", lock({ itemId: "r2", lockId: "k2", ttlMs: 3000 }));
    expect(lockFor(h.result.current.locks, "r2", "nya:hot", Date.now())).not.toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000);
    });
    expect(h.result.current.locks["r2|nya:hot"]).toBeUndefined();
    s.emit("unlock", { columnId: "hot", itemId: "r1", lockId: "old", reason: "released" });
    expect(h.result.current.locks["r1|nya:hot"]).toBeDefined();
    s.emit("unlock", { columnId: "hot", itemId: "r1", lockId: "k1", reason: "released" });
    expect(h.result.current.locks["r1|nya:hot"]).toBeUndefined();
    expect(h.props.onUnlock).toHaveBeenCalledWith(expect.objectContaining({ lockId: "k1" }));
    s.emit("locks", { locks: [lock({ itemId: "r3", lockId: "k3" })] });
    expect(Object.keys(h.result.current.locks)).toEqual(["r3|nya:hot"]);
  });

  it("a saved unlock before its value: the cell shows saving until the version arrives", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { locks: [lock()] });
    s.emit("unlock", { columnId: "hot", itemId: "r1", lockId: "k1", reason: "saved", version: 5 });
    const g = lockFor(h.result.current.locks, "r1", "nya:hot", Date.now());
    expect(g).toMatchObject({ saving: true, name: "Maria Lopez", version: 5 });
    h.set({ data: rows(5) });
    expect(lockFor(h.result.current.locks, "r1", "nya:hot", Date.now())).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(h.props.onReload).not.toHaveBeenCalled();
  });

  it("a saved unlock whose value never comes: one quiet reload after 5 s", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { locks: [lock()] });
    s.emit("unlock", { columnId: "hot", itemId: "r1", lockId: "k1", reason: "saved", version: 5 });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4900);
    });
    expect(h.props.onReload).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(h.props.onReload).toHaveBeenCalledTimes(1);
    expect(h.result.current.locks["r1|nya:hot"]).toBeUndefined();
  });

  it("a saved unlock of an item this list doesn't show: no saving mark, no reload", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { locks: [lock({ itemId: "elsewhere" })] });
    s.emit("unlock", { columnId: "hot", itemId: "elsewhere", lockId: "k1", reason: "saved", version: 5 });
    expect(h.result.current.locks["elsewhere|nya:hot"]).toBeUndefined();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(h.props.onReload).not.toHaveBeenCalled();
  });

  it("a saved unlock of this tab's own cell: no saving mark (our save's answer settles it)", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { locks: [lock({ you: true, name: "Me" })] });
    s.emit("unlock", { columnId: "hot", itemId: "r1", lockId: "k1", reason: "saved", version: 5 });
    expect(h.result.current.locks["r1|nya:hot"]).toBeUndefined();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(6000);
    });
    expect(h.props.onReload).not.toHaveBeenCalled();
  });

  it("a saved unlock whose value is here already: free at once", async () => {
    const h = setup({ data: rows(5) });
    const s = h.f.last();
    await goLive(s, { locks: [lock()] });
    s.emit("unlock", { columnId: "hot", itemId: "r1", lockId: "k1", reason: "saved", version: 5 });
    expect(h.result.current.locks["r1|nya:hot"]).toBeUndefined();
  });

  it("columns frames: one reload 2 s after the last; coverage ends until the next load", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s);
    expect(h.result.current.coveredSince).toBe(READ_1);
    s.emit("columns", { columns: ["hot", "new"], columnsStamp: "c2" });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });
    s.emit("columns", { columns: ["hot", "new", "x"], columnsStamp: "c3" });
    expect(h.result.current.coveredSince).toBeNull();
    expect([...h.result.current.covered.columns]).toEqual(["hot", "new", "x"]);
    expect(h.result.current.covered.columnsStamp).toBe("c3");
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1900);
    });
    expect(h.props.onColumns).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(h.props.onColumns).toHaveBeenCalledTimes(1);
    // the reload lands: covered again from its read time, which is the new cursor
    h.set({ readAt: READ_2 });
    expect(h.result.current.coveredSince).toBe(READ_2);
    expect(s.handle.setCursor).toHaveBeenCalledWith(READ_2);
  });

  it("resync: a quiet reload after a random 0-10 s; its read time becomes the cursor", async () => {
    const h = setup({ random: () => 0.42 });
    const s = h.f.last();
    await goLive(s);
    s.emit("tick", { now: "2026-12-06T10:03:00+00:00" });
    s.emit("resync", { reason: "overflow" });
    expect(h.result.current.coveredSince).toBeNull();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(4100);
    });
    expect(h.props.onResync).not.toHaveBeenCalled();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(200);
    });
    expect(h.props.onResync).toHaveBeenCalledTimes(1);
    expect(s.handle.setCursor).not.toHaveBeenCalled();
    h.set({ readAt: READ_2 });
    expect(s.handle.setCursor).toHaveBeenCalledWith(READ_2);
    expect(h.result.current.coveredSince).toBe(READ_2);
  });

  it("coverage: live from the rows' read time; any other status hides it; a catch-up reconnect restores it", async () => {
    const h = setup();
    const s = h.f.last();
    expect(h.result.current.coveredSince).toBeNull();
    await goLive(s);
    expect(h.result.current.coveredSince).toBe(READ_1);
    expect(h.result.current.covered.columnsStamp).toBe("c1");
    s.status("reconnecting");
    expect(h.result.current.coveredSince).toBeNull();
    s.status("live");
    s.emit("hello", { now: READ_2, locks: [], columns: ["hot"], columnsStamp: "c1", coveredFrom: "2026-12-06T10:04:00+00:00" });
    // nothing is covered until the catch-up itself is in (a drop in between would lose it)
    expect(h.result.current.coveredSince).toBeNull();
    s.emit("cells", { cells: [], until: READ_2 });
    expect(h.result.current.coveredSince).toBe(READ_1);
  });

  it("coverage: a connect without a catch-up (coveredFrom null) covers nothing until a later load", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { now: "2026-12-06T10:01:00+00:00", coveredFrom: null });
    expect(h.result.current.coveredSince).toBeNull();
    h.set({ readAt: READ_2 }); // read after the stream started
    expect(h.result.current.coveredSince).toBe(READ_2);
  });

  it("coverage: rows read before the stream started (no catch-up) are not covered", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { now: "2026-12-06T10:10:00+00:00", coveredFrom: null });
    h.set({ readAt: READ_2 }); // 10:05, before the stream's 10:10
    expect(h.result.current.coveredSince).toBeNull();
  });

  it("coverage: a reconnect after a gap only covers from its own catch-up", async () => {
    const h = setup();
    const s = h.f.last();
    await goLive(s, { coveredFrom: null, now: "2026-12-06T10:01:00+00:00" });
    s.status("reconnecting");
    s.status("live");
    s.emit("hello", { now: READ_2, locks: [], columns: ["hot"], columnsStamp: "c1", coveredFrom: "2026-12-06T10:04:00+00:00" });
    s.emit("cells", { cells: [], until: READ_2 });
    // the rows (10:00) are older than the catch-up (10:04): changes between may be missing
    expect(h.result.current.coveredSince).toBeNull();
  });

  it("passes the stream's bad_session to the page", () => {
    const h = setup();
    h.f.last().opts.onBadSession();
    expect(h.props.onBadSession).toHaveBeenCalled();
  });

  it("reads the session per attempt (a new id needs no new stream)", () => {
    const h = setup();
    h.set({ session: "b".repeat(32) });
    expect(h.f.open).toHaveBeenCalledTimes(1);
    expect(h.f.last().opts.url()).toContain(`session=${"b".repeat(32)}`);
  });
});

describe("coverageOf", () => {
  it("compares server times as times, not text", () => {
    const run = { valid: true, start: "2026-12-06T10:00:00.5+00:00" };
    expect(coverageOf(run, "2026-12-06T10:00:01+00:00")).toBe("2026-12-06T10:00:01+00:00");
    expect(coverageOf(run, "2026-12-06T10:00:00+00:00")).toBeNull();
    expect(coverageOf({ valid: true, start: "junk" }, READ_1)).toBeNull();
    expect(coverageOf(run, null)).toBeNull();
  });
});
