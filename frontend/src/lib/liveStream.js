// The live stream of one view (plan 2026-12-06-cell-lock-live-updates.md, Task 5): Server-Sent
// Events read through fetch() streaming, so the Entra bearer token goes in a header (never in
// the URL; EventSource can't send headers). Our own small reader: the SSE parser, reconnects
// with backoff and the server's cursor, a 60 s silence watchdog, and a pause while the tab is
// hidden. Statuses: connecting | live | reconnecting | hidden | off | stopped.

const BOM = "﻿";
const BACKOFF_MS = [1000, 2000, 4000, 8000, 16000, 30000];
const JITTER = 0.3;
/** A stream that stayed open this long counts as healthy: the backoff starts over. */
export const HEALTHY_MS = 60000;
/** No byte (pings come every 15 s) for this long: the connection is dead, reconnect. */
export const WATCHDOG_MS = 60000;
/** A tab hidden this long closes its stream; it reconnects (with the cursor) when shown. */
export const HIDDEN_CLOSE_MS = 60000;
/** Live updates off (kill switch, or an older API without the route): ask again after this. */
export const OFF_RETRY_MS = 600000;
/** Events that move the cursor and the field holding the server's time. */
const CURSOR_FIELD = { hello: "now", cells: "until", tick: "now" };

/** The wait before reconnect attempt `n` (0-based): 1, 2, 4, 8, 16, 30 s, then 30 s, ±30 %. */
export function backoffDelay(n, random = Math.random) {
  const base = BACKOFF_MS[Math.min(Math.max(0, n), BACKOFF_MS.length - 1)];
  return Math.round(base * (1 + (random() * 2 - 1) * JITTER));
}

/**
 * The SSE text parser (HTML Living Standard, "Interpreting an event stream"): lines end with
 * CRLF, LF or CR (a CR at a chunk's end may be followed by the LF in the next chunk); `data:`
 * lines join with "\n"; `event:` names the event; `retry:` (digits) sets the reconnect delay;
 * lines starting with ":" are comments; a leading BOM is dropped; an empty line dispatches.
 * onEvent({event, data, retry}) — `retry` = the last retry value seen, or null.
 */
export function createSseParser(onEvent) {
  let buf = "";
  let first = true;
  let skipLF = false;
  let name = "";
  let data = [];
  let retry = null;

  function line(text) {
    if (text === "") {
      if (data.length) onEvent({ event: name || "message", data: data.join("\n"), retry });
      name = "";
      data = [];
      return;
    }
    if (text[0] === ":") return;
    const at = text.indexOf(":");
    const field = at === -1 ? text : text.slice(0, at);
    let value = at === -1 ? "" : text.slice(at + 1);
    if (value[0] === " ") value = value.slice(1);
    if (field === "data") data.push(value);
    else if (field === "event") name = value;
    else if (field === "retry" && /^\d+$/.test(value)) retry = Number(value);
  }

  return {
    push(chunk) {
      let s = chunk || "";
      if (first && s) {
        first = false;
        if (s[0] === BOM) s = s.slice(1);
      }
      if (skipLF && s) {
        if (s[0] === "\n") s = s.slice(1);
        skipLF = false;
      }
      buf += s;
      let i;
      while ((i = buf.search(/[\r\n]/)) !== -1) {
        const text = buf.slice(0, i);
        if (buf[i] === "\r") {
          if (i + 1 < buf.length) buf = buf.slice(buf[i + 1] === "\n" ? i + 2 : i + 1);
          else {
            buf = "";
            skipLF = true;
          }
        } else buf = buf.slice(i + 1);
        line(text);
      }
    },
  };
}

/**
 * Open the live stream: `url` (string, or a function read per attempt: a new session id after
 * `bad_session`) gets `since=<cursor>` added. Every attempt fetches a token through `getToken`
 * (after a 401: once with `{forceRefresh: true}`). `onEvent({type, data})` gets each event with
 * its JSON data; `onStatus(status)` each status change; `onBadSession()` a 400 `bad_session`.
 * The cursor is the last `hello.now` / `cells.until` / `tick.now` (server text, never compared
 * with the browser clock); `setCursor` replaces it (after a reload: the rows' `internalReadAt`).
 * Returns {close, setCursor, cursor}. `signal` aborting = close.
 */
export function openLiveStream({
  url,
  getToken,
  onEvent,
  onStatus,
  onBadSession,
  since = null,
  signal,
  fetchImpl = (...args) => fetch(...args),
  doc = typeof document !== "undefined" ? document : null,
  random = Math.random,
  now = () => Date.now(),
}) {
  let cursor = since || null;
  let closed = false;
  let status = null;
  let attempt = 0;
  let forceToken = false;
  let refreshed = false;
  let hiddenPaused = false;
  let ctrl = null;
  let reader = null;
  let sleepTimer = null;
  let wake = null;
  let resume = null;
  let hiddenTimer = null;

  const setStatus = (s) => {
    if (s === status) return;
    status = s;
    try {
      onStatus?.(s);
    } catch {
      // a listener's error never stops the stream
    }
  };

  function sleep(ms) {
    return new Promise((resolve) => {
      wake = resolve;
      sleepTimer = setTimeout(() => {
        sleepTimer = null;
        wake = null;
        resolve();
      }, ms);
    });
  }
  function wakeUp() {
    if (sleepTimer) clearTimeout(sleepTimer);
    sleepTimer = null;
    const w = wake;
    wake = null;
    w?.();
  }
  // Abort the open connection (its read loop then ends like an EOF).
  function dropConnection() {
    try {
      ctrl?.abort();
    } catch {
      // ignored
    }
    const r = reader;
    if (r) Promise.resolve().then(() => r.cancel?.()).catch(() => {});
  }

  function fullUrl() {
    const u = typeof url === "function" ? url() : url;
    if (!cursor) return u;
    return `${u}${u.includes("?") ? "&" : "?"}since=${encodeURIComponent(cursor)}`;
  }

  async function readJson(res) {
    try {
      return await res.json();
    } catch {
      return null;
    }
  }

  function retryLater() {
    const d = backoffDelay(attempt, random);
    attempt += 1;
    return { wait: d, status: "reconnecting" };
  }

  // A refused connect -> what to do next.
  async function refusal(res) {
    const s = res.status;
    if (s === 401) {
      if (!refreshed) {
        refreshed = true;
        forceToken = true;
        return { wait: 0 }; // straight back with a fresh token; the status stays
      }
      return retryLater();
    }
    if (s === 403) return { stop: true };
    const body = await readJson(res);
    const code = body && typeof body === "object" ? body.error : undefined;
    if (s === 404) {
      // the app's {"error": ...} = the view isn't visible; FastAPI's {"detail": ...} = no such
      // route (an older API during a deploy): off for now, silent
      if (body && typeof body === "object" && "error" in body) return { stop: true };
      return { wait: OFF_RETRY_MS, status: "off" };
    }
    if (s === 503 && code === "live_off") return { wait: OFF_RETRY_MS, status: "off" };
    if (s === 400 && code === "bad_session") {
      try {
        onBadSession?.();
      } catch {
        // ignored
      }
      return retryLater();
    }
    if (s === 429 || s >= 500) return retryLater();
    return { stop: true };
  }

  // Read one open stream to its end. -> the server's retry delay (ms) or null.
  async function read(res) {
    const myCtrl = ctrl;
    const parser = createSseParser(dispatch);
    const decoder = new TextDecoder("utf-8");
    let serverRetry = null;
    let bye = false;
    let watchdog = null;
    const arm = () => {
      if (watchdog) clearTimeout(watchdog);
      watchdog = setTimeout(() => {
        watchdog = null;
        if (ctrl === myCtrl) dropConnection();
      }, WATCHDOG_MS);
    };

    function dispatch(ev) {
      if (ev.retry != null) serverRetry = ev.retry;
      let data;
      try {
        data = JSON.parse(ev.data);
      } catch {
        return; // never a crash for a bad frame
      }
      const field = CURSOR_FIELD[ev.event];
      // a hello with a catch-up coming (`coveredFrom`) keeps the old cursor: only the catch-up's
      // `cells.until` moves it, so a drop between the two frames never skips the missed edits
      const catchUpNext = ev.event === "hello" && data?.coveredFrom != null;
      if (field && !catchUpNext && typeof data?.[field] === "string" && data[field]) cursor = data[field];
      if (ev.event === "hello") {
        refreshed = false;
        setStatus("live");
      }
      if (ev.event === "bye") bye = true;
      try {
        onEvent?.({ type: ev.event, data });
      } catch {
        // a handler's error never stops the stream
      }
    }

    try {
      reader = res.body.getReader();
      arm();
      for (;;) {
        const { done, value } = await reader.read();
        if (done || closed) break;
        arm();
        parser.push(decoder.decode(value, { stream: true }));
        if (bye) break;
      }
      if (!closed) parser.push(decoder.decode());
    } catch {
      // aborted (watchdog, hidden, close) or a reset: handled like an EOF
    } finally {
      if (watchdog) clearTimeout(watchdog);
      const r = reader;
      reader = null;
      if (bye && r) Promise.resolve().then(() => r.cancel?.()).catch(() => {});
    }
    return serverRetry;
  }

  // One connection attempt -> {wait, status} | {stop: true} | null (closed / hidden).
  async function connectOnce() {
    ctrl = new AbortController();
    let token;
    try {
      const force = forceToken;
      forceToken = false;
      token = await (force ? getToken({ forceRefresh: true }) : getToken());
    } catch {
      if (closed || hiddenPaused) return null;
      return retryLater();
    }
    if (closed || hiddenPaused) return null;
    let res;
    try {
      res = await fetchImpl(fullUrl(), {
        headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
        signal: ctrl.signal,
        cache: "no-store",
      });
    } catch {
      if (closed || hiddenPaused) return null;
      return retryLater();
    }
    if (closed || hiddenPaused) {
      try {
        res?.body?.getReader?.().cancel?.();
      } catch {
        // ignored
      }
      return null;
    }
    if (!res.ok) return refusal(res);
    const opened = now();
    const serverRetry = await read(res);
    if (closed || hiddenPaused) return null;
    if (now() - opened >= HEALTHY_MS) attempt = 0;
    if (serverRetry != null) {
      attempt += 1;
      return { wait: serverRetry, status: "reconnecting" };
    }
    return retryLater();
  }

  async function run() {
    setStatus("connecting");
    while (!closed) {
      if (hiddenPaused) {
        await new Promise((r) => {
          resume = r;
        });
        resume = null;
        continue;
      }
      const next = await connectOnce();
      if (closed) break;
      if (!next) continue; // hidden: wait for visible
      if (next.stop) {
        setStatus("stopped");
        break;
      }
      if (next.status) setStatus(next.status);
      if (next.wait > 0) await sleep(next.wait);
    }
  }

  function onVisibility() {
    if (closed || !doc) return;
    if (doc.hidden) {
      if (hiddenTimer || hiddenPaused) return;
      hiddenTimer = setTimeout(() => {
        hiddenTimer = null;
        if (closed || !doc.hidden) return;
        hiddenPaused = true;
        setStatus("hidden");
        dropConnection();
        wakeUp();
      }, HIDDEN_CLOSE_MS);
      return;
    }
    if (hiddenTimer) clearTimeout(hiddenTimer);
    hiddenTimer = null;
    if (hiddenPaused) {
      hiddenPaused = false;
      attempt = 0;
      setStatus("reconnecting");
      resume?.();
    }
  }

  function close() {
    if (closed) return;
    closed = true;
    if (hiddenTimer) clearTimeout(hiddenTimer);
    hiddenTimer = null;
    doc?.removeEventListener?.("visibilitychange", onVisibility);
    signal?.removeEventListener?.("abort", close);
    dropConnection();
    wakeUp();
    resume?.();
  }

  const handle = { close, setCursor: (c) => (cursor = c || null), cursor: () => cursor };
  if (signal?.aborted) {
    closed = true;
    return handle;
  }
  signal?.addEventListener?.("abort", close, { once: true });
  doc?.addEventListener?.("visibilitychange", onVisibility);
  if (doc?.hidden) onVisibility();
  run();
  return handle;
}
