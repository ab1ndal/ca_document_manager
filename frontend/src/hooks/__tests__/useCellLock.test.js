// @vitest-environment jsdom
// useCellLock: reserve / heartbeat / idle save / release of the tab's one NYA editor, the
// acquire outcomes (council C6), heartbeat failures (angle review O8), take-overs, leaving.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useCellLock, useEditSession, readEditSession, SESSION_KEY } from "../useCellLock.js";
import { ApiError, LockedError, TimeoutError } from "@/lib/api";
import {
  IDLE_CLOSED,
  IDLE_SAVED,
  IDLE_UNUSED,
  OTHER_TAB_TOAST,
  TAKEN_OVER_BY_YOU,
  UNRESERVED,
  countdownText,
  lockedToast,
  refusedToast,
  takenOverToast,
} from "@/lib/cellLocks";

const HOT = { id: "hot", key: "nya:hot", name: "Hot", type: "text" };
const ROW = { id: "r1", customIdentifier: "05221", "nya:hot": "x", _internal: { "nya:hot": 4 } };
const SESSION = "a".repeat(32);
const lockAnswer = (n = 1) => ({ columnId: "hot", itemId: "r1", name: "Me", you: true, otherTab: false, ttlMs: 20000, lockId: `k${n}`, lease: `L${n}`, maxHoldMs: 900000 });
const gone410 = (reason, name) => new ApiError(410, { error: "lock_lost", reason, ...(name ? { name } : {}) });

function makeApi({ acquire, renew } = {}) {
  let n = 0;
  const api = {
    post: vi.fn(async (path, body) => {
      if (path.endsWith("/cell-locks")) return acquire ? acquire(body, ++n) : lockAnswer(++n);
      if (path.endsWith("/cell-locks/renew")) return renew ? renew(body) : { ttlMs: 20000 };
      throw new Error(`unexpected ${path}`);
    }),
    postNoContent: vi.fn(async () => null),
  };
  api.acquires = () => api.post.mock.calls.filter(([p]) => p.endsWith("/cell-locks"));
  api.renews = () => api.post.mock.calls.filter(([p]) => p.endsWith("/renew"));
  api.releases = () => api.postNoContent.mock.calls.filter(([p]) => p.endsWith("/release"));
  return api;
}

const flush = () => act(async () => {
  for (let i = 0; i < 8; i++) await Promise.resolve();
});
const advance = (ms) => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});

function setup(api, extra = {}) {
  const props = {
    api,
    viewId: "v1",
    session: SESSION,
    renewSession: vi.fn(() => "b".repeat(32)),
    liveStatus: "live",
    locks: {},
    onHeld: vi.fn(),
    onLost: vi.fn(),
    onAnnounce: vi.fn(),
    onEditHere: vi.fn(),
    toast: vi.fn(),
    ...extra,
  };
  const hook = renderHook((p) => useCellLock(p), { initialProps: props });
  return { ...hook, props };
}

function editor(typed = "x") {
  const el = document.createElement("div");
  el.className = "ag-cell-edit-wrapper";
  const input = document.createElement("textarea");
  el.appendChild(input);
  document.body.appendChild(el);
  const ed = {
    el,
    input,
    value: typed,
    readEditorValue: vi.fn(() => ed.value),
    cancelEditor: vi.fn(),
    commitEditor: vi.fn(),
  };
  return ed;
}

async function begin(hook, ed, extra = {}) {
  act(() => {
    hook.result.current.begin({
      row: ROW, column: HOT, readEditorValue: ed.readEditorValue, cancelEditor: ed.cancelEditor,
      commitEditor: ed.commitEditor, editorEl: ed.el, ...extra,
    });
  });
  await flush();
}

describe("useCellLock", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = "";
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("reserves the cell, then renews every 7 s", async () => {
    const api = makeApi();
    const hook = setup(api);
    const ed = editor();
    await begin(hook, ed);
    expect(api.acquires()[0][1]).toEqual({ itemId: "r1", columnId: "hot", session: SESSION });
    expect(hook.result.current.editing).toMatchObject({ itemId: "r1", key: "nya:hot", mode: "held", phase: "active" });
    await advance(7000);
    expect(api.renews()).toHaveLength(1);
    expect(api.renews()[0][1]).toEqual({ itemId: "r1", columnId: "hot", lease: "L1" });
    ed.input.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    await advance(7000);
    expect(api.renews()).toHaveLength(2);
    expect(hook.props.toast).not.toHaveBeenCalled();
  });

  // the table (spec 2026-12-11): the cell is reserved at the first input, not on open
  describe('lockOn: "input"', () => {
    it("opening reserves nothing and shows nothing; the first input reserves once", async () => {
      const api = makeApi();
      const hook = setup(api);
      const ed = editor();
      let handle;
      act(() => {
        handle = hook.result.current.begin({
          row: ROW, column: HOT, readEditorValue: ed.readEditorValue, cancelEditor: ed.cancelEditor,
          commitEditor: ed.commitEditor, editorEl: ed.el, lockOn: "input",
        });
      });
      await flush();
      expect(api.acquires()).toHaveLength(0);
      expect(hook.result.current.editing).toBeNull();
      await advance(25000); // no idle save either: nothing is held
      expect(ed.commitEditor).not.toHaveBeenCalled();
      act(() => hook.result.current.input(handle));
      await flush();
      expect(api.acquires()).toHaveLength(1);
      expect(hook.result.current.editing).toMatchObject({ itemId: "r1", mode: "held" });
      act(() => hook.result.current.input(handle));
      await flush();
      expect(api.acquires()).toHaveLength(1);
    });

    it("closed before any input: nothing to free", async () => {
      const api = makeApi();
      const hook = setup(api);
      await begin(hook, editor(), { lockOn: "input" });
      act(() => {
        void hook.result.current.end();
      });
      await flush();
      expect(api.acquires()).toHaveLength(0);
      expect(api.releases()).toHaveLength(0);
    });

    const beginLazy = (hook, ed) => {
      let handle;
      act(() => {
        handle = hook.result.current.begin({
          row: ROW, column: HOT, readEditorValue: ed.readEditorValue, cancelEditor: ed.cancelEditor,
          commitEditor: ed.commitEditor, editorEl: ed.el, lockOn: "input",
        });
      });
      return handle;
    };

    it("a save asked while the first input's reservation is on its way waits for it and carries the lease", async () => {
      let grant;
      const api = makeApi({ acquire: () => new Promise((r) => { grant = r; }) });
      const hook = setup(api);
      const handle = beginLazy(hook, editor("typed"));
      act(() => hook.result.current.input(handle));
      await flush();
      expect(hook.result.current.lockPending("r1", "hot")).toBeTruthy();
      const waiting = hook.result.current.whenLocked("r1", "hot");
      act(() => {
        void hook.result.current.end(); // the editor closed (Tab, Enter, a click elsewhere)
      });
      await flush();
      grant(lockAnswer(1));
      const ans = await act(() => waiting);
      expect(ans.kind).toBe("held");
      expect(ans.options).toMatchObject({ lease: "L1", session: SESSION });
      expect(api.releases()).toHaveLength(0); // the save frees it
      expect(hook.result.current.lockPending("r1", "hot")).toBeNull();
      expect(hook.result.current.whenLocked("r1", "hot")).toBeNull();
    });

    it("refused while a save waits (the editor already closed): nothing saved, the toast says who", async () => {
      let refuse;
      const api = makeApi({ acquire: () => new Promise((_r, j) => { refuse = j; }) });
      const hook = setup(api);
      const handle = beginLazy(hook, editor("typed"));
      act(() => hook.result.current.input(handle));
      await flush();
      const waiting = hook.result.current.whenLocked("r1", "hot");
      act(() => {
        void hook.result.current.end();
      });
      await flush();
      refuse(new LockedError({ error: "locked", name: "Maria Lopez" }));
      const ans = await act(() => waiting);
      expect(ans.kind).toBe("refused");
      expect(hook.props.onHeld).not.toHaveBeenCalled();
      expect(hook.props.toast).toHaveBeenCalledWith(lockedToast("Maria Lopez"), "info", undefined);
    });

    it("an editor opened without input closes unsaved after 30 s; with input it stays", async () => {
      const api = makeApi();
      const hook = setup(api);
      const ed = editor();
      beginLazy(hook, ed);
      await advance(29000);
      expect(ed.cancelEditor).not.toHaveBeenCalled();
      await advance(1500);
      expect(ed.cancelEditor).toHaveBeenCalledTimes(1);
      expect(ed.commitEditor).not.toHaveBeenCalled();
      expect(api.acquires()).toHaveLength(0);
      expect(hook.props.onAnnounce).toHaveBeenCalledWith(IDLE_UNUSED);

      const ed2 = editor();
      const handle = beginLazy(hook, ed2);
      await advance(5000);
      act(() => hook.result.current.input(handle));
      await flush();
      await advance(26000);
      expect(ed2.cancelEditor).not.toHaveBeenCalled();
    });

    it("refused at the first input: the editor closes, the input is dropped, the toast says who", async () => {
      const api = makeApi({ acquire: () => { throw new LockedError({ error: "locked", name: "Maria Lopez" }); } });
      const hook = setup(api);
      const ed = editor("typed");
      let handle;
      act(() => {
        handle = hook.result.current.begin({
          row: ROW, column: HOT, readEditorValue: ed.readEditorValue, cancelEditor: ed.cancelEditor,
          commitEditor: ed.commitEditor, editorEl: ed.el, lockOn: "input",
        });
      });
      act(() => hook.result.current.input(handle));
      await flush();
      expect(ed.cancelEditor).toHaveBeenCalled();
      expect(hook.props.onHeld).not.toHaveBeenCalled();
      expect(hook.props.toast).toHaveBeenCalledWith(lockedToast("Maria Lopez"), "info", undefined);
      expect(hook.result.current.editing).toBeNull();
    });
  });

  it("refused: closes the editor, keeps the typed text and names the holder", async () => {
    const api = makeApi({ acquire: () => { throw new LockedError({ error: "locked", name: "Maria Lopez", ttlMs: 15000, otherTab: false }); } });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    expect(ed.cancelEditor).toHaveBeenCalled();
    expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "locked", "Maria Lopez", false);
    expect(hook.props.toast).toHaveBeenCalledWith(refusedToast("Maria Lopez"), "warning", undefined);
    expect(hook.result.current.editing).toBeNull();
    expect(api.releases()).toHaveLength(0);
  });

  it("refused with nothing typed: only the toast", async () => {
    const api = makeApi({ acquire: () => { throw new LockedError({ error: "locked", name: "Maria Lopez" }); } });
    const hook = setup(api);
    const ed = editor("x"); // the value it opened with
    await begin(hook, ed);
    expect(ed.cancelEditor).toHaveBeenCalled();
    expect(hook.props.onHeld).not.toHaveBeenCalled();
    expect(hook.props.toast).toHaveBeenCalledWith(lockedToast("Maria Lopez"), "info", undefined);
  });

  it("refused by my other tab: the toast offers Edit here", async () => {
    const api = makeApi({ acquire: () => { throw new LockedError({ error: "locked", name: "Me", otherTab: true }); } });
    const hook = setup(api);
    await begin(hook, editor("x"));
    const [text, , opts] = hook.props.toast.mock.calls[0];
    expect(text).toBe(OTHER_TAB_TOAST);
    opts.action.onClick();
    expect(hook.props.onEditHere).toHaveBeenCalledWith(ROW, HOT);
  });

  it("idle: the countdown from 10 s, then saves at 30 s", async () => {
    const api = makeApi();
    const hook = setup(api);
    const ed = editor("changed");
    await begin(hook, ed);
    await advance(9000);
    expect(hook.result.current.editing.phase).toBe("active");
    await advance(1000);
    expect(hook.result.current.editing).toMatchObject({ phase: "warning", secondsLeft: 20 });
    expect(hook.props.onAnnounce).toHaveBeenCalledWith(countdownText(20));
    await advance(10000);
    expect(hook.props.onAnnounce).toHaveBeenCalledWith(countdownText(10));
    await advance(5000);
    expect(hook.props.onAnnounce).toHaveBeenCalledWith(countdownText(5));
    expect(ed.commitEditor).not.toHaveBeenCalled();
    await advance(5000);
    expect(ed.commitEditor).toHaveBeenCalledTimes(1);
    expect(hook.props.onAnnounce).toHaveBeenLastCalledWith(IDLE_SAVED);
    // the save goes with the reservation: the server frees the cell
    expect(hook.result.current.saveOptions("r1", "hot")).toEqual({ lease: "L1", session: SESSION, onSettled: expect.any(Function) });
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    expect(api.releases()).toHaveLength(0);
  });

  it("idle with nothing changed: frees the cell and says closed", async () => {
    const api = makeApi();
    const hook = setup(api);
    const ed = editor("x");
    await begin(hook, ed);
    await advance(30000);
    expect(ed.commitEditor).toHaveBeenCalled();
    expect(api.releases()).toHaveLength(1);
    expect(api.releases()[0][1]).toEqual({ itemId: "r1", columnId: "hot", lease: "L1" });
    expect(api.releases()[0][2]).toMatchObject({ keepalive: true });
    expect(hook.props.onAnnounce).toHaveBeenLastCalledWith(IDLE_CLOSED);
  });

  it("any key, a selection change or a scroll inside the editor resets the idle time", async () => {
    const api = makeApi();
    const hook = setup(api);
    const ed = editor("changed");
    await begin(hook, ed);
    await advance(12000);
    expect(hook.result.current.editing.phase).toBe("warning");
    ed.input.dispatchEvent(new KeyboardEvent("keydown", { key: "Shift", bubbles: true }));
    await flush();
    expect(hook.result.current.editing.phase).toBe("active");
    await advance(9000);
    ed.input.focus();
    document.dispatchEvent(new Event("selectionchange"));
    await advance(9000);
    ed.input.dispatchEvent(new Event("scroll")); // scroll doesn't bubble: caught in capture
    await advance(9000);
    ed.input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
    await advance(9000);
    expect(ed.commitEditor).not.toHaveBeenCalled();
    expect(hook.result.current.editing.phase).toBe("active");
    // a key outside the editor isn't activity
    const outside = document.createElement("input");
    document.body.appendChild(outside);
    outside.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    await advance(30000);
    expect(ed.commitEditor).toHaveBeenCalled();
  });

  it("without the editor's element, input inside the grid editor still counts", async () => {
    const api = makeApi();
    const hook = setup(api);
    const ed = editor("changed");
    await begin(hook, ed, { editorEl: null });
    await advance(25000);
    ed.input.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    await advance(25000);
    expect(ed.commitEditor).not.toHaveBeenCalled();
  });

  it("heartbeat 503 x3 keeps the editor open, quietly, and keeps trying", async () => {
    let fail = 3;
    const api = makeApi({ renew: () => { if (fail-- > 0) throw new ApiError(503, null); return { ttlMs: 20000 }; } });
    const hook = setup(api);
    const ed = editor("changed");
    await begin(hook, ed);
    for (let i = 0; i < 4; i++) {
      ed.input.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
      await advance(7000);
    }
    expect(api.renews()).toHaveLength(4);
    expect(api.renews()[3][1].lease).toBe("L1");
    expect(ed.cancelEditor).not.toHaveBeenCalled();
    expect(hook.props.toast).not.toHaveBeenCalled();
    expect(hook.result.current.editing.mode).toBe("held");
  });

  it("410 expired: reserves again quietly and renews with the new lease", async () => {
    let first = true;
    const api = makeApi({ renew: (body) => { if (first) { first = false; throw gone410("expired"); } return { ttlMs: 20000, lease: body.lease }; } });
    const hook = setup(api);
    const ed = editor("changed");
    await begin(hook, ed);
    await advance(7000);
    expect(api.acquires()).toHaveLength(2);
    ed.input.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    await advance(7000);
    expect(api.renews().at(-1)[1].lease).toBe("L2");
    expect(hook.props.toast).not.toHaveBeenCalled();
    expect(ed.cancelEditor).not.toHaveBeenCalled();
  });

  it("410 expired, then refused on the re-reservation: the cell is lost", async () => {
    const api = makeApi({
      acquire: (_b, n) => { if (n === 1) return lockAnswer(1); throw new LockedError({ error: "locked", name: "Alex Chen" }); },
      renew: () => { throw gone410("expired"); },
    });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    await advance(7000);
    expect(ed.cancelEditor).toHaveBeenCalled();
    expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "taken_over", "Alex Chen", false);
    expect(hook.props.toast).toHaveBeenCalledWith(takenOverToast("Alex Chen"), "warning", undefined);
    expect(hook.props.onLost).toHaveBeenCalledWith(expect.objectContaining({ name: "Alex Chen", byYou: false }));
  });

  it("410 taken_over on renew: lost, with the name", async () => {
    const api = makeApi({ renew: () => { throw gone410("taken_over", "Alex Chen"); } });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    await advance(7000);
    expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "taken_over", "Alex Chen", false);
    expect(hook.result.current.editing).toBeNull();
    expect(api.releases()).toHaveLength(0);
  });

  it("410 max_hold: saves as for a pause", async () => {
    const api = makeApi({ renew: () => { throw gone410("max_hold"); } });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    await advance(7000);
    expect(ed.commitEditor).toHaveBeenCalled();
    expect(ed.cancelEditor).not.toHaveBeenCalled();
  });

  it("429 too_many_locks: unlocked mode with the couldn't-reserve toast", async () => {
    const api = makeApi({ acquire: () => { throw new ApiError(429, { error: "too_many_locks" }); } });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    expect(hook.result.current.editing.mode).toBe("unlocked");
    expect(ed.cancelEditor).not.toHaveBeenCalled();
    expect(hook.props.toast).toHaveBeenCalledWith(UNRESERVED, "info", undefined);
    // no heartbeats without a reservation
    await advance(14000);
    expect(api.renews()).toHaveLength(0);
  });

  it("network error / timeout: unlocked mode, one toast in 5 minutes", async () => {
    let n = 0;
    const api = makeApi({ acquire: () => { n += 1; throw n === 1 ? new ApiError(0, null) : new TimeoutError(4000); } });
    const hook = setup(api);
    await begin(hook, editor("mine"));
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    await begin(hook, editor("mine"));
    expect(api.acquires()).toHaveLength(2);
    expect(hook.result.current.editing.mode).toBe("unlocked");
    expect(hook.props.toast.mock.calls.filter(([t]) => t === UNRESERVED)).toHaveLength(1);
  });

  it("live_off 503: unlocked mode, no toast, no further acquire until the stream is live", async () => {
    const api = makeApi({ acquire: () => { throw new ApiError(503, { error: "live_off" }); } });
    const hook = setup(api, { liveStatus: "off" });
    const ed = editor("mine");
    await begin(hook, ed);
    expect(hook.result.current.editing.mode).toBe("unlocked");
    expect(hook.props.toast).not.toHaveBeenCalled();
    expect(ed.cancelEditor).not.toHaveBeenCalled();
    await begin(hook, editor("mine"));
    expect(api.acquires()).toHaveLength(1);
    hook.rerender({ ...hook.props, liveStatus: "live" });
    await begin(hook, editor("mine"));
    expect(api.acquires()).toHaveLength(2);
  });

  it("route-missing 404 (an older API): unlocked mode, silent, editor stays", async () => {
    const api = makeApi({ acquire: () => { throw new ApiError(404, { detail: "Not Found" }); } });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    expect(hook.result.current.editing.mode).toBe("unlocked");
    expect(ed.cancelEditor).not.toHaveBeenCalled();
    expect(hook.props.toast).not.toHaveBeenCalled();
    await begin(hook, editor("mine"));
    expect(api.acquires()).toHaveLength(1);
  });

  it("not_in_view 409 / app 404: closes the editor and keeps the typed text", async () => {
    for (const err of [new ApiError(409, { error: "not_in_view" }), new ApiError(404, { error: "not_found" })]) {
      const api = makeApi({ acquire: () => { throw err; } });
      const hook = setup(api);
      const ed = editor("mine");
      await begin(hook, ed);
      expect(ed.cancelEditor).toHaveBeenCalled();
      expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "gone", null, false);
      expect(hook.props.toast).toHaveBeenCalled();
      hook.unmount();
    }
  });

  it("bad_session: a new session id, then one retry", async () => {
    const api = makeApi({ acquire: (body, n) => { if (n === 1) throw new ApiError(400, { error: "bad_session" }); return lockAnswer(n); } });
    const hook = setup(api);
    await begin(hook, editor("mine"));
    expect(hook.props.renewSession).toHaveBeenCalled();
    expect(api.acquires()).toHaveLength(2);
    expect(api.acquires()[1][1].session).toBe("b".repeat(32));
    expect(hook.result.current.editing.mode).toBe("held");
  });

  it("a save with the reservation: no release (both orders of end and the edit request)", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    // edit request first
    expect(hook.result.current.saveOptions("r1", "hot")).toEqual({ lease: "L1", session: SESSION, onSettled: expect.any(Function) });
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    expect(api.releases()).toHaveLength(0);
    // end first, the edit request in the same tick
    await begin(hook, editor("mine"));
    act(() => {
      void hook.result.current.end();
      expect(hook.result.current.saveOptions("r1", "hot")).toEqual({ lease: "L2", session: SESSION, onSettled: expect.any(Function) });
    });
    await flush();
    expect(api.releases()).toHaveLength(0);
    expect(hook.result.current.editing).toBeNull();
  });

  it("Esc (no save): frees the cell", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    expect(api.releases()).toHaveLength(1);
    await advance(14000);
    expect(api.renews()).toHaveLength(0);
  });

  it("an editor closed before the reservation answered: the late reservation is freed", async () => {
    let resolve;
    const api = makeApi({ acquire: () => new Promise((r) => { resolve = r; }) });
    const hook = setup(api);
    await begin(hook, editor("mine"));
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    await act(async () => {
      resolve(lockAnswer(1));
    });
    await flush();
    expect(api.releases()).toHaveLength(1);
    expect(api.releases()[0][1].lease).toBe("L1");
  });

  it("a second begin frees the first cell", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    await begin(hook, editor("x"), { row: { ...ROW, id: "r2" } });
    expect(api.releases()).toHaveLength(1);
    expect(api.releases()[0][1]).toEqual({ itemId: "r1", columnId: "hot", lease: "L1" });
    expect(hook.result.current.editing.itemId).toBe("r2");
  });

  it("a taken-over unlock with my lockId: lost, with the name", async () => {
    const api = makeApi();
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    act(() => hook.result.current.handleUnlock({ columnId: "hot", itemId: "r1", lockId: "other", reason: "taken_over", by: "X" }));
    expect(ed.cancelEditor).not.toHaveBeenCalled();
    act(() => hook.result.current.handleUnlock({ columnId: "hot", itemId: "r1", lockId: "k1", reason: "taken_over", by: "Alex Chen" }));
    expect(ed.cancelEditor).toHaveBeenCalled();
    expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "taken_over", "Alex Chen", false);
    expect(hook.props.toast).toHaveBeenCalledWith(takenOverToast("Alex Chen"), "warning", undefined);
  });

  it("taken over by my other tab: the own-tab words, never my name", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    act(() => hook.result.current.handleUnlock({ columnId: "hot", itemId: "r1", lockId: "k1", reason: "taken_over", by: "Me", byYou: true }));
    expect(hook.props.toast).toHaveBeenCalledWith(TAKEN_OVER_BY_YOU, "warning", undefined);
    expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "taken_over", "Me", true);
  });

  it("pagehide: a keepalive release with the cached token; pageshow (bfcache): reserve again", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    expect(api.releases()).toHaveLength(1);
    expect(api.releases()[0][2]).toMatchObject({ keepalive: true, fireAndForget: true, cachedToken: true });
    const show = new Event("pageshow");
    show.persisted = true;
    act(() => {
      window.dispatchEvent(show);
    });
    await flush();
    expect(api.acquires()).toHaveLength(2);
    expect(hook.result.current.editing.mode).toBe("held");
  });

  it("pageshow (bfcache) refused: the refused path", async () => {
    const api = makeApi({ acquire: (_b, n) => { if (n === 1) return lockAnswer(1); throw new LockedError({ error: "locked", name: "Maria Lopez" }); } });
    const hook = setup(api);
    const ed = editor("mine");
    await begin(hook, ed);
    act(() => {
      window.dispatchEvent(new Event("pagehide"));
    });
    const show = new Event("pageshow");
    show.persisted = true;
    act(() => {
      window.dispatchEvent(show);
    });
    await flush();
    expect(ed.cancelEditor).toHaveBeenCalled();
    expect(hook.props.onHeld).toHaveBeenCalledWith(ROW, HOT, "mine", "locked", "Maria Lopez", false);
  });

  it("Retry of a held edit while someone edits the cell: no request, the locked toast", () => {
    const api = makeApi();
    const locks = { "r1|nya:hot": { itemId: "r1", key: "nya:hot", name: "Maria Lopez", you: false, otherTab: false, expiresAt: Date.now() + 20000 } };
    const hook = setup(api, { locks });
    expect(hook.result.current.retryAllowed("r1", "nya:hot")).toBe(false);
    expect(hook.props.toast).toHaveBeenCalledWith(lockedToast("Maria Lopez"), "info", undefined);
    hook.rerender({ ...hook.props, locks: {} });
    expect(hook.result.current.retryAllowed("r1", "nya:hot")).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe("useEditSession", () => {
  const fakeStorage = (init = {}) => {
    const m = new Map(Object.entries(init));
    return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), m };
  };
  function fakeChannel() {
    const listeners = [];
    const sent = [];
    const ch = {
      postMessage: (m) => sent.push(m),
      addEventListener: (_t, fn) => listeners.push(fn),
      removeEventListener: () => {},
      close: vi.fn(),
      receive: (data) => listeners.forEach((fn) => fn({ data })),
      sent,
    };
    return ch;
  }

  it("keeps the stored id across a reload; writes a new one when none", () => {
    const s = fakeStorage({ [SESSION_KEY]: SESSION });
    expect(readEditSession(s)).toBe(SESSION);
    const empty = fakeStorage();
    const id = readEditSession(empty);
    expect(id).toMatch(/^[0-9a-f]{32}$/);
    expect(empty.m.get(SESSION_KEY)).toBe(id);
  });

  it("a duplicated tab (another tab answers with the same id) takes a new id", () => {
    const s = fakeStorage({ [SESSION_KEY]: SESSION });
    const ch = fakeChannel();
    const { result } = renderHook(() => useEditSession({ storage: s, channel: () => ch }));
    expect(result.current[0]).toBe(SESSION);
    expect(ch.sent).toEqual([{ type: "ping", id: SESSION }]);
    act(() => ch.receive({ type: "pong", id: SESSION }));
    expect(result.current[0]).not.toBe(SESSION);
    expect(s.m.get(SESSION_KEY)).toBe(result.current[0]);
  });

  it("answers another tab's ping for its own id, and keeps it", () => {
    const s = fakeStorage({ [SESSION_KEY]: SESSION });
    const ch = fakeChannel();
    const { result } = renderHook(() => useEditSession({ storage: s, channel: () => ch }));
    act(() => ch.receive({ type: "ping", id: SESSION }));
    expect(ch.sent.at(-1)).toEqual({ type: "pong", id: SESSION });
    expect(result.current[0]).toBe(SESSION);
    act(() => ch.receive({ type: "pong", id: "c".repeat(32) }));
    expect(result.current[0]).toBe(SESSION);
  });

  it("a failed save with the reservation frees the cell once it settles", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    let opts;
    act(() => {
      opts = hook.result.current.saveOptions("r1", "hot");
      void hook.result.current.end();
    });
    await flush();
    expect(api.releases()).toHaveLength(0); // the save may free it
    act(() => opts.onSettled(false)); // a 409 / timeout: the server kept it
    await flush();
    expect(api.releases()).toHaveLength(1);
    expect(api.releases()[0][1]).toEqual({ itemId: "r1", columnId: "hot", lease: "L1" });
    act(() => opts.onSettled(false)); // once only
    await flush();
    expect(api.releases()).toHaveLength(1);
  });

  it("a save that went through: nothing to free", async () => {
    const api = makeApi();
    const hook = setup(api);
    await begin(hook, editor("mine"));
    let opts;
    act(() => {
      opts = hook.result.current.saveOptions("r1", "hot");
      void hook.result.current.end();
    });
    await flush();
    act(() => opts.onSettled(true));
    await flush();
    expect(api.releases()).toHaveLength(0);
  });

  it("an older editor's end never ends the open one", async () => {
    const api = makeApi();
    const hook = setup(api);
    let first;
    act(() => {
      first = hook.result.current.begin({ row: ROW, column: HOT, readEditorValue: () => "a", editorEl: null });
    });
    await flush();
    await begin(hook, editor("b"), { row: { ...ROW, id: "r2" } });
    act(() => {
      void hook.result.current.end(first);
    });
    await flush();
    expect(hook.result.current.editing).toMatchObject({ itemId: "r2", mode: "held" });
  });

  it("a late answer of a closed editor never frees the lease the reopened editor of that cell shares", async () => {
    const answers = [];
    const api = makeApi({ acquire: () => new Promise((resolve) => answers.push(resolve)) });
    const hook = setup(api);
    const ed = editor();
    await begin(hook, ed); // acquire #1 pending
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    await begin(hook, editor()); // the same cell again: acquire #2 pending
    expect(api.acquires()).toHaveLength(2);
    // same session: the server answers both with one lease; the second answer lands first
    await act(async () => {
      answers[1](lockAnswer(1));
      await Promise.resolve();
    });
    await flush();
    await act(async () => {
      answers[0](lockAnswer(1));
      await Promise.resolve();
    });
    await flush();
    expect(api.releases()).toHaveLength(0);
    expect(hook.result.current.editing.mode).toBe("held");
  });

  it("reopening a cell waits for its release before reserving it again", async () => {
    let releaseDone;
    const api = makeApi();
    api.postNoContent = vi.fn(() => new Promise((r) => (releaseDone = r)));
    api.releases = () => api.postNoContent.mock.calls.filter(([p]) => p.endsWith("/release"));
    const hook = setup(api);
    await begin(hook, editor());
    act(() => {
      void hook.result.current.end();
    });
    await flush();
    expect(api.releases()).toHaveLength(1);
    await begin(hook, editor());
    expect(api.acquires()).toHaveLength(1); // still waiting for the release
    await act(async () => {
      releaseDone(null);
    });
    await flush();
    expect(api.acquires()).toHaveLength(2);
  });
});
