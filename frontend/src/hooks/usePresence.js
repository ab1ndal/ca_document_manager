// This tab's position in the open view (live presence, spec
// docs/superpowers/specs/2026-12-11-live-presence-design.md, "Browser -> server"): the focused
// table cell or the open detail panel, sent while the view's stream is live. At most one send
// per 250 ms (the trailing send carries the latest position), a heartbeat every 10 s while the
// tab is visible (the server ages a silent tab out after 30 s), a re-send after every `hello`
// (the server's map was re-learned), a `leave` on a view change, unmount and `pagehide`.
import { useCallback, useEffect, useRef } from "react";
import { sendPresence } from "@/lib/api";
import { PRESENCE_HEARTBEAT_MS, PRESENCE_THROTTLE_MS, presenceBody } from "@/lib/presence";

const samePos = (a, b) => (a?.item ?? null) === (b?.item ?? null) && (a?.column ?? null) === (b?.column ?? null) && (a?.label ?? null) === (b?.label ?? null);

// Best effort: a lost send is repeated by the next move or heartbeat; whether live works at all
// is the stream's to say (LiveStatus), so a refused send is not reported here.
function quietly(run) {
  try {
    Promise.resolve(run()).catch(() => {});
  } catch {
    // same as a refused send
  }
}

/**
 * usePresence({api, viewId, session, status, helloSeq, send?, doc?, win?}) -> {setTable(pos),
 * setPanel(pos)}. `pos` = {item: row key, label: row label, column: column key} or null; the
 * panel's position wins while it is set. `status` / `helloSeq` come from useLiveView.
 */
export function usePresence({
  api,
  viewId,
  session,
  status,
  helloSeq,
  send = sendPresence,
  doc = typeof document !== "undefined" ? document : null,
  win = typeof window !== "undefined" ? window : null,
}) {
  const live = status === "live" && !!viewId;
  const latest = useRef({});
  // the latest props for timers and listeners (declared first: the effects below read them)
  useEffect(() => {
    latest.current = { api, viewId, session, live, send, doc };
  });
  const pos = useRef({ table: null, panel: null });
  const t = useRef({ lastAt: -Infinity, timer: null, sentFor: null });

  const body = () => {
    const { table, panel } = pos.current;
    const p = panel ? { ...panel, column: null, where: "panel" } : { ...(table || {}), where: "table" };
    return presenceBody({ session: latest.current.session, ...p });
  };

  const sendNow = useCallback(() => {
    const L = latest.current;
    if (!L.live || !L.session) return;
    t.current.lastAt = Date.now();
    t.current.sentFor = L.viewId;
    quietly(() => L.send(L.api, L.viewId, body()));
  }, []);

  const schedule = useCallback(() => {
    const st = t.current;
    if (!latest.current.live || st.timer) return;
    const wait = st.lastAt + PRESENCE_THROTTLE_MS - Date.now();
    if (wait <= 0) sendNow();
    else
      st.timer = setTimeout(() => {
        st.timer = null;
        sendNow();
      }, wait);
  }, [sendNow]);

  // a new view starts in no cell (a new session keeps the position: it is the same tab)
  useEffect(() => {
    pos.current = { table: null, panel: null };
  }, [viewId]);

  // the old view / session is left at once (not after the stream's grace)
  useEffect(() => {
    const st = t.current;
    return () => {
      clearTimeout(st.timer);
      st.timer = null;
      st.lastAt = -Infinity;
      const was = st.sentFor;
      st.sentFor = null;
      if (was && was === viewId && session) {
        quietly(() => latest.current.send(api, viewId, presenceBody({ session, leave: true })));
      }
    };
  }, [api, viewId, session]);

  // live (every hello: the server re-learned the map) -> send now; heartbeat while visible
  useEffect(() => {
    if (!live) return undefined;
    schedule();
    const beat = setInterval(() => {
      if (!latest.current.doc?.hidden) sendNow();
    }, PRESENCE_HEARTBEAT_MS);
    return () => clearInterval(beat);
  }, [live, helloSeq, schedule, sendNow]);

  // shown again: at once (a hidden tab sent no heartbeat and may have aged out)
  useEffect(() => {
    if (!doc) return undefined;
    const onVis = () => {
      if (!doc.hidden) schedule();
    };
    doc.addEventListener("visibilitychange", onVis);
    return () => doc.removeEventListener("visibilitychange", onVis);
  }, [doc, schedule]);

  useEffect(() => {
    if (!win) return undefined;
    const onHide = () => {
      const L = latest.current;
      if (!t.current.sentFor || !L.session) return;
      quietly(() =>
        L.send(L.api, t.current.sentFor, presenceBody({ session: L.session, leave: true }), {
          keepalive: true,
          fireAndForget: true,
          cachedToken: true,
        })
      );
    };
    win.addEventListener("pagehide", onHide);
    return () => win.removeEventListener("pagehide", onHide);
  }, [win]);

  const setTable = useCallback(
    (p) => {
      if (samePos(pos.current.table, p)) return;
      pos.current = { ...pos.current, table: p || null };
      if (!pos.current.panel) schedule();
    },
    [schedule]
  );
  const setPanel = useCallback(
    (p) => {
      if (samePos(pos.current.panel, p) && !!pos.current.panel === !!p) return;
      pos.current = { ...pos.current, panel: p || null };
      schedule();
    },
    [schedule]
  );
  return { setTable, setPanel };
}
