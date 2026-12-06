import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { createSseParser, openLiveStream, backoffDelay } from "../liveStream.js";

// ------------------------------------------------------------------ helpers

const enc = new TextEncoder();

/** A response body the test feeds by hand (`push` text or bytes, `end`, `fail`). */
function streamBody() {
  const queue = [];
  let waiting = null;
  let ended = false;
  let error = null;
  const settle = (fn) => {
    const w = waiting;
    waiting = null;
    if (w) fn(w);
  };
  const reader = {
    read() {
      if (queue.length) return Promise.resolve({ done: false, value: queue.shift() });
      if (error) return Promise.reject(error);
      if (ended) return Promise.resolve({ done: true, value: undefined });
      return new Promise((resolve, reject) => {
        waiting = { resolve, reject };
      });
    },
    cancel: vi.fn(() => {
      ended = true;
      settle((w) => w.resolve({ done: true, value: undefined }));
      return Promise.resolve();
    }),
  };
  return {
    res: { ok: true, status: 200, body: { getReader: () => reader } },
    reader,
    push(chunk) {
      const value = typeof chunk === "string" ? enc.encode(chunk) : chunk;
      if (waiting) settle((w) => w.resolve({ done: false, value }));
      else queue.push(value);
    },
    end() {
      ended = true;
      settle((w) => w.resolve({ done: true, value: undefined }));
    },
    fail(e) {
      error = e;
      settle((w) => w.reject(e));
    },
  };
}

const answer = (status, body) => ({ ok: false, status, json: async () => body, body: null });
const frame = (event, data, retry) => `event: ${event}\n${retry != null ? `retry: ${retry}\n` : ""}data: ${JSON.stringify(data)}\n\n`;

function fakeDoc() {
  const doc = new EventTarget();
  doc.hidden = false;
  doc.setHidden = (h) => {
    doc.hidden = h;
    doc.dispatchEvent(new Event("visibilitychange"));
  };
  return doc;
}

function setup({ responses = [], since = "2026-12-06T10:00:00+00:00", random = () => 0.5, extra = {} } = {}) {
  const fetchImpl = vi.fn();
  for (const r of responses) fetchImpl.mockImplementationOnce(typeof r === "function" ? r : async () => r);
  fetchImpl.mockImplementation(async () => {
    throw new TypeError("network");
  });
  const events = [];
  const statuses = [];
  const getToken = vi.fn(async () => "tok");
  const doc = fakeDoc();
  const handle = openLiveStream({
    url: "https://api/x/live?session=S",
    getToken,
    onEvent: (e) => events.push(e),
    onStatus: (s) => statuses.push(s),
    since,
    fetchImpl,
    doc,
    random,
    ...extra,
  });
  return { fetchImpl, events, statuses, getToken, doc, handle };
}

const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms);
const urlOf = (fetchImpl, i) => fetchImpl.mock.calls[i][0];

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

// ------------------------------------------------------------------ parser

describe("createSseParser", () => {
  const collect = () => {
    const out = [];
    const p = createSseParser((e) => out.push(e));
    return { out, p };
  };

  it("joins multi-line data, reads event names and skips comments", () => {
    const { out, p } = collect();
    p.push(": ping\n\nevent: cells\ndata: {\"a\":\ndata: 1}\n\ndata: plain\n\n");
    expect(out).toEqual([
      { event: "cells", data: '{"a":\n1}', retry: null },
      { event: "message", data: "plain", retry: null },
    ]);
  });

  it("reads retry and strips one space after the colon", () => {
    const { out, p } = collect();
    p.push("event: bye\nretry: 2500\ndata:x\n\n");
    expect(out).toEqual([{ event: "bye", data: "x", retry: 2500 }]);
  });

  it("splits on CRLF and CR, also across chunk boundaries", () => {
    const { out, p } = collect();
    p.push("event: a\r\ndata: 1\r");
    p.push("\n\r");
    p.push("\nevent: b\rdata: 2\r\rda");
    p.push("ta: 3\n\n");
    expect(out.map((e) => [e.event, e.data])).toEqual([["a", "1"], ["b", "2"], ["message", "3"]]);
  });

  it("strips a leading BOM", () => {
    const { out, p } = collect();
    p.push("﻿event: hello\ndata: {}\n\n");
    expect(out).toEqual([{ event: "hello", data: "{}", retry: null }]);
  });

  it("an event with no data is not dispatched", () => {
    const { out, p } = collect();
    p.push("event: x\n\n");
    expect(out).toEqual([]);
  });
});

describe("backoffDelay", () => {
  it("1, 2, 4, 8, 16, 30 s with jitter of 30 %", () => {
    expect([0, 1, 2, 3, 4, 5, 6].map((n) => backoffDelay(n, () => 0.5))).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000]);
    expect(backoffDelay(0, () => 0)).toBe(700);
    expect(backoffDelay(0, () => 1)).toBe(1300);
  });
});

// ------------------------------------------------------------------ stream

describe("openLiveStream", () => {
  it("sends the bearer token in a header, never in the URL, and the cursor as since", async () => {
    const b = streamBody();
    const { fetchImpl, handle } = setup({ responses: [b.res] });
    await tick();
    const [url, init] = fetchImpl.mock.calls[0];
    expect(url).toBe("https://api/x/live?session=S&since=2026-12-06T10%3A00%3A00%2B00%3A00");
    expect(url).not.toContain("tok");
    expect(init.headers).toEqual({ Authorization: "Bearer tok", Accept: "text/event-stream" });
    expect(init.cache).toBe("no-store");
    handle.close();
  });

  it("goes live on hello, passes events on and advances the cursor", async () => {
    const b = streamBody();
    const { events, statuses, handle } = setup({ responses: [b.res] });
    await tick();
    expect(statuses).toEqual(["connecting"]);
    b.push(frame("hello", { now: "T1", locks: [] }));
    await tick();
    expect(statuses).toEqual(["connecting", "live"]);
    expect(handle.cursor()).toBe("T1");
    b.push(frame("cells", { cells: [], until: "T2" }));
    b.push(frame("tick", { now: "T3" }));
    await tick();
    expect(events.map((e) => e.type)).toEqual(["hello", "cells", "tick"]);
    expect(events[1].data).toEqual({ cells: [], until: "T2" });
    expect(handle.cursor()).toBe("T3");
    handle.close();
  });

  it("a hello announcing a catch-up keeps the old cursor until the catch-up's cells are in", async () => {
    const b = streamBody();
    const { handle } = setup({ responses: [b.res] });
    await tick();
    const before = handle.cursor();
    b.push(frame("hello", { now: "T9", locks: [], coveredFrom: before }));
    await tick();
    // a drop here reconnects from the old cursor: the missed edits are caught up again
    expect(handle.cursor()).toBe(before);
    b.push(frame("cells", { cells: [], until: "T9" }));
    await tick();
    expect(handle.cursor()).toBe("T9");
    handle.close();
  });

  it("an abrupt EOF backs off and reconnects with the cursor (like bye)", async () => {
    const b1 = streamBody();
    const b2 = streamBody();
    const { fetchImpl, statuses, handle } = setup({ responses: [b1.res, b2.res] });
    await tick();
    b1.push(frame("hello", { now: "T1" }));
    b1.push(frame("cells", { cells: [], until: "T9" }));
    await tick();
    b1.end();
    await tick();
    expect(statuses.at(-1)).toBe("reconnecting");
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    await tick(1000);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(urlOf(fetchImpl, 1)).toContain("since=T9");
    handle.close();
  });

  it("a connection reset is handled like an EOF", async () => {
    const b1 = streamBody();
    const b2 = streamBody();
    const { fetchImpl, handle } = setup({ responses: [b1.res, b2.res] });
    await tick();
    b1.push(frame("hello", { now: "T1" }));
    await tick();
    b1.fail(new TypeError("network error"));
    await tick(1000);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(urlOf(fetchImpl, 1)).toContain("since=T1");
    handle.close();
  });

  it("bye uses the server's retry delay", async () => {
    const b1 = streamBody();
    const b2 = streamBody();
    const { fetchImpl, events, handle } = setup({ responses: [b1.res, b2.res] });
    await tick();
    b1.push(frame("hello", { now: "T1" }));
    b1.push(frame("bye", { reason: "shutdown" }, 5000));
    await tick();
    expect(events.at(-1)).toEqual({ type: "bye", data: { reason: "shutdown" } });
    await tick(4900);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    await tick(100);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    handle.close();
  });

  it("backs off 1, 2, 4, 8, 16, 30 s on network errors", async () => {
    const { fetchImpl, statuses, handle } = setup();
    await tick();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    const waits = [1000, 2000, 4000, 8000, 16000, 30000, 30000];
    for (const [i, w] of waits.entries()) {
      await tick(w - 1);
      expect(fetchImpl).toHaveBeenCalledTimes(i + 1);
      await tick(1);
      expect(fetchImpl).toHaveBeenCalledTimes(i + 2);
    }
    expect(statuses).toEqual(["connecting", "reconnecting"]);
    handle.close();
  });

  it("the backoff resets after 60 s of a healthy stream", async () => {
    const bodies = [streamBody(), streamBody(), streamBody(), streamBody()];
    const { fetchImpl, handle } = setup({ responses: bodies.map((b) => b.res) });
    await tick();
    bodies[0].end(); // fails fast: next wait 1 s
    await tick(1000);
    bodies[1].end(); // next wait 2 s
    await tick(2000);
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    bodies[2].push(frame("hello", { now: "T" }));
    for (let i = 0; i < 4; i += 1) {
      await tick(15000);
      bodies[2].push(": ping\n\n");
    }
    bodies[2].end(); // healthy for 60 s: back to 1 s
    await tick(1000);
    expect(fetchImpl).toHaveBeenCalledTimes(4);
    handle.close();
  });

  it("a 401 gets a new token once, then backs off", async () => {
    const { fetchImpl, getToken, handle } = setup({ responses: [answer(401, {}), answer(401, {})] });
    await tick();
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(getToken).toHaveBeenCalledTimes(2);
    expect(getToken.mock.calls[1][0]).toEqual({ forceRefresh: true });
    await tick(999);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    await tick(1);
    expect(fetchImpl).toHaveBeenCalledTimes(3);
    handle.close();
  });

  it("403 and an app 404 stop for good", async () => {
    for (const r of [answer(403, { error: "forbidden" }), answer(404, { error: "not_found" })]) {
      const { fetchImpl, statuses, handle } = setup({ responses: [r] });
      await tick();
      expect(statuses.at(-1)).toBe("stopped");
      await tick(3600000);
      expect(fetchImpl).toHaveBeenCalledTimes(1);
      handle.close();
    }
  });

  it("FastAPI's route-missing 404 is off, retried after 10 min", async () => {
    const b = streamBody();
    const { fetchImpl, statuses, handle } = setup({ responses: [answer(404, { detail: "Not Found" }), b.res] });
    await tick();
    expect(statuses.at(-1)).toBe("off");
    await tick(599999);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    await tick(1);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    b.push(frame("hello", { now: "T" }));
    await tick();
    expect(statuses.at(-1)).toBe("live");
    handle.close();
  });

  it("live_off is off, retried after 10 min; live_busy backs off", async () => {
    const off = setup({ responses: [answer(503, { error: "live_off" })] });
    await tick();
    expect(off.statuses.at(-1)).toBe("off");
    await tick(599999);
    expect(off.fetchImpl).toHaveBeenCalledTimes(1);
    off.handle.close();

    const busy = setup({ responses: [answer(503, { error: "live_busy" })] });
    await tick();
    expect(busy.statuses.at(-1)).toBe("reconnecting");
    await tick(1000);
    expect(busy.fetchImpl).toHaveBeenCalledTimes(2);
    busy.handle.close();
  });

  it("429 backs off", async () => {
    const { fetchImpl, handle } = setup({ responses: [answer(429, { error: "too_many_streams" })] });
    await tick(1000);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    handle.close();
  });

  it("bad_session asks for a new session id, then backs off", async () => {
    let url = "https://api/x/live?session=OLD";
    const onBadSession = vi.fn(() => {
      url = "https://api/x/live?session=NEW";
    });
    const { fetchImpl, handle } = setup({
      responses: [answer(400, { error: "bad_session" })],
      extra: { url: () => url, onBadSession },
    });
    await tick();
    expect(onBadSession).toHaveBeenCalledTimes(1);
    await tick(1000);
    expect(urlOf(fetchImpl, 1)).toContain("session=NEW");
    handle.close();
  });

  it("the watchdog reconnects after 60 s without bytes", async () => {
    const b1 = streamBody();
    const b2 = streamBody();
    const { fetchImpl, handle } = setup({ responses: [b1.res, b2.res] });
    await tick();
    b1.push(frame("hello", { now: "T1" }));
    await tick(59999);
    expect(b1.reader.cancel).not.toHaveBeenCalled();
    await tick(1);
    expect(b1.reader.cancel).toHaveBeenCalled();
    await tick(1300);
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(urlOf(fetchImpl, 1)).toContain("since=T1");
    handle.close();
  });

  it("pings keep the watchdog quiet", async () => {
    const b = streamBody();
    const { fetchImpl, handle } = setup({ responses: [b.res] });
    await tick();
    b.push(frame("hello", { now: "T1" }));
    for (let i = 0; i < 8; i += 1) {
      await tick(15000);
      b.push(": ping\n\n");
    }
    expect(b.reader.cancel).not.toHaveBeenCalled();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    handle.close();
  });

  it("hidden for 60 s closes the stream; visible reconnects with since", async () => {
    const b1 = streamBody();
    const b2 = streamBody();
    const { fetchImpl, statuses, doc, handle } = setup({ responses: [b1.res, b2.res] });
    await tick();
    b1.push(frame("hello", { now: "T1" }));
    await tick();
    doc.setHidden(true);
    await tick(30000);
    b1.push(": ping\n\n");
    doc.setHidden(false); // back before 60 s: nothing happens
    doc.setHidden(true); // hidden again: 60 s from now
    await tick(29999);
    b1.push(": ping\n\n");
    await tick(30000);
    expect(statuses.at(-1)).toBe("live");
    b1.push(": ping\n\n");
    await tick(1);
    expect(statuses.at(-1)).toBe("hidden");
    expect(b1.reader.cancel).toHaveBeenCalled();
    await tick(600000);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    doc.setHidden(false);
    await tick();
    expect(fetchImpl).toHaveBeenCalledTimes(2);
    expect(urlOf(fetchImpl, 1)).toContain("since=T1");
    handle.close();
  });

  it("an abort through signal closes and never reconnects", async () => {
    const b = streamBody();
    const ctrl = new AbortController();
    const { fetchImpl, handle } = setup({ responses: [b.res], extra: { signal: ctrl.signal } });
    await tick();
    b.push(frame("hello", { now: "T1" }));
    await tick();
    ctrl.abort();
    await tick();
    expect(b.reader.cancel).toHaveBeenCalled();
    await tick(3600000);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
    handle.close();
  });

  it("close during a backoff wait never reconnects", async () => {
    const { fetchImpl, handle } = setup();
    await tick();
    handle.close();
    await tick(3600000);
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("setCursor replaces the cursor for the next connect", async () => {
    const b1 = streamBody();
    const b2 = streamBody();
    const { fetchImpl, handle } = setup({ responses: [b1.res, b2.res] });
    await tick();
    b1.push(frame("hello", { now: "T1" }));
    await tick();
    handle.setCursor("R1");
    b1.end();
    await tick(1000);
    expect(urlOf(fetchImpl, 1)).toContain("since=R1");
    handle.close();
  });

  it("without a cursor no since is sent", async () => {
    const { fetchImpl, handle } = setup({ since: null });
    await tick();
    expect(urlOf(fetchImpl, 0)).toBe("https://api/x/live?session=S");
    handle.close();
  });

  it("an event whose data isn't JSON is skipped", async () => {
    const b = streamBody();
    const { events, handle } = setup({ responses: [b.res] });
    await tick();
    b.push("event: cells\ndata: {broken\n\n");
    b.push(frame("tick", { now: "T" }));
    await tick();
    expect(events.map((e) => e.type)).toEqual(["tick"]);
    handle.close();
  });
});
