// @vitest-environment jsdom
// Browser error and view-load reporting: batching, size split, dedupe, scrubbing, failures.
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import limits from "../../../../tests/fixtures/client_events_limits.json";

async function load() {
  vi.resetModules();
  return import("../telemetry.js");
}

const sentBodies = (post) => post.mock.calls.map(([, body]) => body);
const sentEvents = (post) => sentBodies(post).flatMap((b) => b.events);
const settle = async () => {
  for (let i = 0; i < 10; i++) await Promise.resolve();
};

describe("telemetry", () => {
  let warn;
  beforeEach(() => {
    vi.useFakeTimers();
    warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("is off under tests unless explicitly enabled", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main" });
    t.reportError(new Error("boom"));
    await t.flush();
    expect(post).not.toHaveBeenCalled();
  });

  it("batches up to 10 and flushes on visibility hidden", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b1", page: "main", enabled: true });
    const uninstall = t.installGlobalHandlers(window);
    for (let i = 0; i < 3; i++) t.reportError(new Error(`e${i}`));
    await settle();
    expect(post).not.toHaveBeenCalled();

    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    await settle();
    expect(post).toHaveBeenCalledTimes(1);
    const [path, body, opts] = post.mock.calls[0];
    expect(path).toBe("/api/client-events");
    expect(body).toMatchObject({ build: "b1", page: "main" });
    expect(body.events.map((e) => e.message)).toEqual(["e0", "e1", "e2"]);
    expect(opts).toMatchObject({ keepalive: true, timeoutMs: 5000 });
    delete document.visibilityState;
    uninstall();

    // the 10th queued event schedules a flush (idle / 2 s fallback)
    for (let i = 0; i < 10; i++) t.reportError(new Error(`f${i}`));
    await vi.advanceTimersByTimeAsync(2100);
    expect(post).toHaveBeenCalledTimes(2);
    expect(sentBodies(post)[1].events).toHaveLength(10);
  });

  it("flushes every 30 s", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportError(new Error("one"));
    await vi.advanceTimersByTimeAsync(30000 + 2100);
    expect(sentEvents(post).map((e) => e.message)).toEqual(["one"]);
  });

  it("never flushes while a view load is in flight", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    const done = t.trackViewLoad();
    for (let i = 0; i < 10; i++) t.reportError(new Error(`e${i}`));
    await vi.advanceTimersByTimeAsync(5000);
    expect(post).not.toHaveBeenCalled();
    done();
    await vi.advanceTimersByTimeAsync(2100);
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("every POST body stays under the server limit", async () => {
    const t = await load();
    expect(t.MAX_POST_BYTES).toBe(limits.maxPostBytes);
    expect(t.MAX_POST_BYTES).toBeLessThan(limits.serverLimit);
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "x".repeat(40), page: "main", enabled: true });
    const chunk = 'a"b\\c\n€✓';
    for (let i = 0; i < 10; i++) {
      const e = new Error(`${i} ${chunk.repeat(60)}`);
      e.stack = `${i}\n${chunk.repeat(300)}`;
      t.reportError(e, { source: `s${i}`.padEnd(200, "€") });
    }
    await t.flush();
    const bodies = sentBodies(post);
    expect(bodies.length).toBeGreaterThanOrEqual(2);
    for (const b of bodies) {
      expect(new TextEncoder().encode(JSON.stringify(b)).length).toBeLessThanOrEqual(limits.maxPostBytes);
      expect(b.events.length).toBeLessThanOrEqual(20);
    }
    const events = sentEvents(post);
    expect(events.map((e) => e.message.split(" ")[0])).toEqual(["0", "1", "2", "3", "4", "5", "6", "7", "8", "9"]);
    for (const e of events) {
      expect([...e.message].length).toBeLessThanOrEqual(300);
      expect([...e.stack].length).toBeLessThanOrEqual(1500);
      expect([...e.source].length).toBeLessThanOrEqual(80);
    }
  });

  it("a 413 is warned once and not retried", async () => {
    const t = await load();
    const post = vi.fn(async () => {
      throw Object.assign(new Error("too large"), { status: 413 });
    });
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportError(new Error("a"));
    await t.flush();
    t.reportError(new Error("b"));
    await t.flush();
    await t.flush();
    expect(post).toHaveBeenCalledTimes(2); // one per batch, never a retry of the same one
    expect(sentEvents(post).map((e) => e.message)).toEqual(["a", "b"]);
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("dedupes same message+source within 60 s and caps 20 errors per page load", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportError(new Error("same"), { source: "a.js" });
    t.reportError(new Error("same"), { source: "a.js" });
    t.reportError(new Error("same"), { source: "b.js" });
    await t.flush();
    expect(sentEvents(post)).toHaveLength(2);
    vi.advanceTimersByTime(61000);
    t.reportError(new Error("same"), { source: "a.js" });
    for (let i = 0; i < 30; i++) t.reportError(new Error(`n${i}`));
    await t.flush();
    await t.flush();
    expect(sentEvents(post)).toHaveLength(20);
  });

  it("scrubs emails, JWTs and UUIDs before sending", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    const e = new Error(
      "user jane.doe@example.com token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc rfi 0f8fad5b-d9cb-469f-a165-70867728950e",
    );
    e.stack = "at x?code=SECRET123&state=abc";
    t.reportError(e);
    await t.flush();
    const [ev] = sentEvents(post);
    expect(ev.message).not.toMatch(/jane|eyJ|0f8fad5b/);
    expect(ev.message).toContain("<redacted>");
    expect(ev.stack).not.toMatch(/SECRET123/);
  });

  it("post failure never throws and warns once", async () => {
    const t = await load();
    const post = vi.fn(async () => {
      throw new Error("offline");
    });
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportError(new Error("a"));
    await expect(t.flush()).resolves.toBeUndefined();
    t.reportError(new Error("b"));
    await expect(t.flush()).resolves.toBeUndefined();
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it("a synchronous post failure never throws either", async () => {
    const t = await load();
    const post = vi.fn(() => {
      throw new Error("no token");
    });
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportError(new Error("a"));
    await expect(t.flush()).resolves.toBeUndefined();
  });

  it("an unknown page is sent as 'other'", async () => {
    const t = await load();
    expect(t.pageName("reports")).toBe("other");
    expect(t.pageName(null)).toBe("other");
    expect(t.pageName("dashboard")).toBe("dashboard");
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "reports", enabled: true });
    t.reportError(new Error("a"));
    await t.flush();
    expect(sentBodies(post)[0].page).toBe("other");
    t.reportError(new Error("b"), { page: "x" });
    await t.flush();
    expect(sentBodies(post)[1].page).toBe("other");
    t.setTelemetryContext({ page: "dashboard" });
    t.reportError(new Error("c"));
    await t.flush();
    expect(sentBodies(post)[2].page).toBe("dashboard");
  });

  it("events of different pages go in different POSTs", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportError(new Error("a"));
    t.setTelemetryContext({ page: "setup" });
    t.reportError(new Error("b"));
    await t.flush();
    expect(sentBodies(post).map((b) => [b.page, b.events.map((e) => e.message)])).toEqual([
      ["main", ["a"]],
      ["setup", ["b"]],
    ]);
  });

  it("view_load keeps group with_nya and sends an unknown group as null", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    t.reportViewLoad({ projectId: "p1", ms: 512.345, serverMs: 400, totalMs: 450, outcome: "ok", retried: false, cachedFirst: true, group: "with_nya" });
    t.reportViewLoad({ projectId: "p1", ms: 900000, outcome: "timeout", group: "later_group" });
    await t.flush();
    const [a, b] = sentEvents(post);
    expect(a).toEqual({ kind: "view_load", projectId: "p1", ms: 512.3, serverMs: 400, totalMs: 450, outcome: "ok", retried: false, cachedFirst: true, group: "with_nya" });
    expect(b.group).toBeNull();
    expect(b.ms).toBe(600000);
    expect(b.serverMs).toBeUndefined();
  });

  it("parseServerTiming reads view and total from one header and from two joined headers; ignores malformed entries", async () => {
    const { parseServerTiming } = await load();
    expect(parseServerTiming("view;dur=412.0, total;dur=440.3")).toEqual({ view: 412, total: 440.3 });
    expect(parseServerTiming('view;desc="build";dur=12, total;dur=20, db;dur=3')).toEqual({ view: 12, total: 20, db: 3 });
    expect(parseServerTiming("view;dur=abc, ;dur=4, total, total;dur=7, =;dur=1")).toEqual({ total: 7 });
    expect(parseServerTiming(null)).toEqual({});
    expect(parseServerTiming("")).toEqual({});
  });

  it("global handlers report errors and rejections, never the reporter's own", async () => {
    const t = await load();
    const post = vi.fn(async () => null);
    t.initTelemetry({ post, build: "b", page: "main", enabled: true });
    const uninstall = t.installGlobalHandlers(window);
    const err = new Error("global");
    window.dispatchEvent(new ErrorEvent("error", { error: err, message: "global", filename: "https://app/assets/main-abc.js?v=1", lineno: 3, colno: 9 }));
    const own = new Error("mine");
    own.stack = "Error: mine\n at flush (src/lib/telemetry.js:10:2)";
    window.dispatchEvent(new ErrorEvent("error", { error: own, message: "mine" }));
    const rej = new Event("unhandledrejection");
    rej.reason = new Error("rejected");
    window.dispatchEvent(rej);
    uninstall();
    await t.flush();
    const events = sentEvents(post);
    expect(events.map((e) => [e.kind, e.message])).toEqual([
      ["error", "global"],
      ["rejection", "rejected"],
    ]);
    expect(events[0]).toMatchObject({ source: "/assets/main-abc.js", line: 3, col: 9 });
  });
});
