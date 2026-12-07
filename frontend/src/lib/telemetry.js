// Browser error and view-load reports for the ops pages (`POST /api/client-events`).
//
// Telemetry never gets in the way: reports are queued and sent in batches, off the request path
// (idle time, never while a view load runs), failures are swallowed with one console warning a
// session and never shown to the user. Under tests it is off unless `initTelemetry` is asked
// with `enabled: true`.
import { GROUPS } from "@/lib/viewGroups";

export const CLIENT_EVENTS_PATH = "/api/client-events";
/** The server's `page` enum; any other value is sent as "other" so a batch never 422s. */
export const TELEMETRY_PAGES = ["main", "setup", "highlights", "admin", "dashboard", "login", "other"];
/** One POST body at most (UTF-8 bytes): ~4 KB under the server's 16 KB limit and the 64 KB keepalive budget. */
export const MAX_POST_BYTES = 12288;
export const FLUSH_AT = 10; // queued events that trigger a flush
export const MAX_EVENTS_PER_POST = 20; // server limit
export const FLUSH_EVERY_MS = 30000;
export const POST_TIMEOUT_MS = 5000;
const IDLE_FALLBACK_MS = 2000;
const DEDUPE_MS = 60000;
const MAX_ERRORS_PER_LOAD = 20;
const MAX_QUEUE = 100; // a broken post: drop the oldest, never grow without bound
const MAX_MS = 600000;
const CAPS = { message: 300, source: 80, stack: 1500, build: 40, id: 64 };
const OUTCOMES = new Set(["ok", "timeout", "error", "offline"]);
const GROUP_KEYS = new Set(GROUPS.map((g) => g.key));
const OWN_FILE = "telemetry.js";

// The server applies the same scrub; doing it here too keeps the data off the wire.
const REDACT = "<redacted>";
const SCRUBS = [
  [/\b(code|state|nonce|token)=[^&\s"'<>]+/gi, `$1=${REDACT}`],
  [/eyJ[A-Za-z0-9_-]{4,}(?:\.[A-Za-z0-9_-]+){0,2}/g, REDACT],
  [/[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/g, REDACT],
  [/\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b/g, REDACT],
  [/\b[0-9a-fA-F]{16,}\b/g, REDACT],
];

const TEST_MODE = import.meta.env.MODE === "test";

const state = {
  enabled: !TEST_MODE,
  post: null,
  build: "",
  page: "other",
  projectId: null,
  queue: [], // {page, event}
  seen: new Map(), // message|source -> time last accepted
  errors: 0,
  warned: false,
  flushing: null,
  scheduled: false,
  interval: null,
  inFlight: 0,
};

/** Any value not in the server's page list (a page added later, null) -> "other". */
export function pageName(value) {
  return TELEMETRY_PAGES.includes(value) ? value : "other";
}

/** `name;dur=x` entries of a Server-Timing value (repeated headers arrive joined by ", "). */
export function parseServerTiming(value) {
  const out = {};
  if (typeof value !== "string") return out;
  for (const entry of value.split(",")) {
    const [name, ...params] = entry.split(";").map((s) => s.trim());
    if (!name || !/^[\w-]+$/.test(name)) continue;
    for (const p of params) {
      const m = /^dur=([0-9]+(?:\.[0-9]+)?)$/.exec(p);
      if (m) out[name] = Number(m[1]);
    }
  }
  return out;
}

function scrub(text) {
  let s = text;
  for (const [pattern, repl] of SCRUBS) s = s.replace(pattern, repl);
  return s;
}

// Capped by code points, as the server counts them (never splits a surrogate pair).
function cap(text, n) {
  if (text == null) return undefined;
  const chars = Array.from(String(text));
  return chars.length > n ? chars.slice(0, n).join("") : chars.join("");
}

const clean = (text, n) => (text == null || text === "" ? undefined : cap(scrub(String(text)), n));

function sourceOf(filename) {
  if (!filename) return undefined;
  try {
    return new URL(filename, "http://x").pathname;
  } catch {
    return String(filename);
  }
}

const intOrUndef = (v) => (Number.isInteger(v) && v >= 0 && v <= 10_000_000 ? v : undefined);
const msOrUndef = (v) =>
  typeof v === "number" && Number.isFinite(v) ? Math.round(Math.min(MAX_MS, Math.max(0, v)) * 10) / 10 : undefined;

function withoutUndefined(obj) {
  for (const k of Object.keys(obj)) if (obj[k] === undefined) delete obj[k];
  return obj;
}

const bytes = (body) => new TextEncoder().encode(JSON.stringify(body)).length;

function warnOnce(err) {
  if (state.warned) return;
  state.warned = true;
  try {
    console.warn("Telemetry could not be sent; further failures are not shown.", err?.status ?? err?.name ?? "");
  } catch {
    // never let reporting fail
  }
}

function enqueue(event, page) {
  state.queue.push({ page: pageName(page ?? state.page), event });
  if (state.queue.length > MAX_QUEUE) state.queue.splice(0, state.queue.length - MAX_QUEUE);
  if (state.queue.length >= FLUSH_AT) scheduleFlush();
}

/**
 * Starts reporting: `post(path, body, opts)` resolves on 204 (`api.postNoContent`), `build` the
 * deployed build id, `page` the page shown. `enabled` overrides the test-mode default.
 */
export function initTelemetry({ post, build, page, projectId, enabled } = {}) {
  if (enabled !== undefined) state.enabled = !!enabled;
  if (!state.enabled) return;
  if (post) state.post = post;
  if (build !== undefined) state.build = cap(build ?? "", CAPS.build) ?? "";
  if (page !== undefined) state.page = pageName(page);
  if (projectId !== undefined) state.projectId = projectId || null;
  if (!state.interval) state.interval = setInterval(() => scheduleFlush(), FLUSH_EVERY_MS);
  if (state.queue.length) scheduleFlush();
}

/** The page and project shown now (sent with every later report). */
export function setTelemetryContext({ page, projectId } = {}) {
  if (page !== undefined) state.page = pageName(page);
  if (projectId !== undefined) state.projectId = projectId || null;
}

/** One browser error. kind: "error" | "rejection" | "render". Never throws. */
export function reportError(error, { kind = "error", page, projectId, requestId, source, line, col } = {}) {
  try {
    if (!state.enabled) return;
    const message = clean(error?.message ?? (typeof error === "string" ? error : String(error)), CAPS.message);
    const src = clean(source, CAPS.source);
    const key = `${message ?? ""}|${src ?? ""}`;
    const now = Date.now();
    const last = state.seen.get(key);
    if (last !== undefined && now - last < DEDUPE_MS) return;
    if (state.errors >= MAX_ERRORS_PER_LOAD) return;
    state.seen.set(key, now);
    state.errors += 1;
    if (page !== undefined) state.page = pageName(page);
    const pid = projectId === undefined ? state.projectId : projectId;
    enqueue(
      withoutUndefined({
        kind: ["error", "rejection", "render"].includes(kind) ? kind : "error",
        message,
        source: src,
        stack: clean(error?.stack, CAPS.stack),
        line: intOrUndef(line),
        col: intOrUndef(col),
        projectId: pid ? cap(pid, CAPS.id) : undefined,
        requestId: requestId ? cap(requestId, CAPS.id) : undefined,
      }),
    );
  } catch {
    // the reporter never reports (or raises) its own failures
  }
}

/** One view load's timings: ms in the browser, serverMs / totalMs from Server-Timing. */
export function reportViewLoad({ projectId, ms, serverMs, totalMs, outcome, retried, cachedFirst, group } = {}) {
  try {
    if (!state.enabled) return;
    const pid = projectId === undefined ? state.projectId : projectId;
    enqueue(
      withoutUndefined({
        kind: "view_load",
        projectId: pid ? cap(pid, CAPS.id) : undefined,
        ms: msOrUndef(ms),
        serverMs: msOrUndef(serverMs),
        totalMs: msOrUndef(totalMs),
        outcome: OUTCOMES.has(outcome) ? outcome : undefined,
        retried: typeof retried === "boolean" ? retried : undefined,
        cachedFirst: typeof cachedFirst === "boolean" ? cachedFirst : undefined,
        group: GROUP_KEYS.has(group) ? group : null,
      }),
    );
  } catch {
    // never let reporting fail
  }
}

/** Marks a view load in flight (deferred flushes wait for it). Returns its end function. */
export function trackViewLoad() {
  state.inFlight += 1;
  let ended = false;
  return () => {
    if (ended) return;
    ended = true;
    state.inFlight = Math.max(0, state.inFlight - 1);
  };
}

function idle(fn) {
  if (typeof window !== "undefined" && typeof window.requestIdleCallback === "function") {
    window.requestIdleCallback(fn, { timeout: IDLE_FALLBACK_MS });
  } else {
    setTimeout(fn, IDLE_FALLBACK_MS);
  }
}

/** A flush in idle time, put off while a view load runs (it competes with the 8 s budget). */
function scheduleFlush() {
  if (state.scheduled || !state.enabled) return;
  state.scheduled = true;
  const run = () => {
    if (state.inFlight > 0) {
      idle(run);
      return;
    }
    state.scheduled = false;
    void flush();
  };
  idle(run);
}

// The next POST body: events of one page, in order, while it fits MAX_POST_BYTES. Events are
// capped before they are queued (< 2.5 KB each), so the first always fits.
function nextBody() {
  const page = state.queue[0].page;
  const body = { events: [], build: state.build, page };
  for (const item of state.queue) {
    if (item.page !== page || body.events.length >= MAX_EVENTS_PER_POST) break;
    body.events.push(item.event);
    if (body.events.length > 1 && bytes(body) > MAX_POST_BYTES) {
      body.events.pop();
      break;
    }
  }
  state.queue.splice(0, body.events.length);
  return body;
}

/** Sends everything queued, one POST after the other. Never throws. */
export function flush({ keepalive = false } = {}) {
  if (!state.enabled || !state.post) return Promise.resolve();
  if (state.flushing) return state.flushing;
  const run = (async () => {
    await null; // state.flushing is set before the loop runs (an empty queue ends at once)
    try {
      while (state.queue.length) {
        const body = nextBody();
        try {
          await state.post(CLIENT_EVENTS_PATH, body, { keepalive, timeoutMs: POST_TIMEOUT_MS });
        } catch (err) {
          // Lost (never retried: a 413 would fail again, an expired token at unload too).
          warnOnce(err);
          if (err?.status !== 413) break; // offline / auth: try the rest at the next flush
        }
      }
    } catch (err) {
      warnOnce(err);
    } finally {
      state.flushing = null;
    }
  })();
  state.flushing = run;
  return run;
}

const isOwn = (err) => typeof err?.stack === "string" && err.stack.includes(OWN_FILE);

/** window error / unhandledrejection reporting and the flush when the tab is hidden. -> uninstall */
export function installGlobalHandlers(target = window) {
  const onError = (e) => {
    if (isOwn(e.error)) return;
    reportError(e.error ?? e.message, { kind: "error", source: sourceOf(e.filename), line: e.lineno, col: e.colno });
  };
  const onRejection = (e) => {
    if (isOwn(e.reason)) return;
    reportError(e.reason, { kind: "rejection" });
  };
  const doc = target.document ?? (typeof document !== "undefined" ? document : null);
  const onVisibility = () => {
    if (doc?.visibilityState === "hidden") void flush({ keepalive: true });
  };
  target.addEventListener("error", onError);
  target.addEventListener("unhandledrejection", onRejection);
  doc?.addEventListener("visibilitychange", onVisibility);
  return () => {
    target.removeEventListener("error", onError);
    target.removeEventListener("unhandledrejection", onRejection);
    doc?.removeEventListener("visibilitychange", onVisibility);
  };
}
