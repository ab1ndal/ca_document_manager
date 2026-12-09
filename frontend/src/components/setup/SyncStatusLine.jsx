import React, { useEffect, useRef, useState } from "react";
import { Block, Facts, Note, StatusDot } from "@/components/setup/parts";
import { kindUi } from "@/lib/itemKinds";
import { enabledKinds } from "@/lib/kindLocation";
import {
  RECENT_SYNCS_LINK,
  failingSince,
  failingText,
  fetchKindRuns,
  kindStatuses,
} from "@/lib/syncStatus";

const TIMEOUT_MS = 8000;
const TICK_MS = 60_000;
// The project detail is re-read (`onRefresh`) every minute while the page is visible, every
// 15 s while a kind's sync runs (so "Syncing now…" ends when the run does).
export const REFRESH_MS = 60_000;
export const RUNNING_REFRESH_MS = 15_000;

/**
 * Calls `refresh()` every `delay` ms while the document is visible: paused while hidden (on
 * return, at once when a refresh is due), never two at a time (`inFlight` is shared across
 * delay changes), stopped on unmount. `onDone` runs after each refresh.
 */
function usePolling(refresh, delay, onDone) {
  const refreshRef = useRef(refresh);
  const doneRef = useRef(onDone);
  const inFlight = useRef(false);
  const lastAt = useRef(0); // the last refresh (or the mount) time
  useEffect(() => {
    refreshRef.current = refresh;
    doneRef.current = onDone;
  });
  const enabled = !!refresh;
  useEffect(() => {
    if (!enabled) return undefined;
    let alive = true;
    let timer = null;
    const hidden = () => typeof document !== "undefined" && document.hidden;
    const schedule = (wait) => {
      clearTimeout(timer);
      timer = setTimeout(tick, Math.max(0, wait));
    };
    async function tick() {
      timer = null;
      if (!alive || hidden()) return; // hidden: resumed by visibilitychange
      if (inFlight.current) {
        schedule(delay);
        return;
      }
      inFlight.current = true;
      try {
        await refreshRef.current?.();
      } catch {
        // the line keeps the last known status; the next tick tries again
      } finally {
        inFlight.current = false;
        lastAt.current = Date.now();
      }
      if (!alive) return;
      doneRef.current?.();
      schedule(delay);
    }
    const onVisibility = () => {
      if (!alive) return;
      if (hidden()) {
        clearTimeout(timer);
        timer = null;
      } else if (timer === null) schedule(lastAt.current + delay - Date.now());
    };
    if (!lastAt.current) lastAt.current = Date.now();
    schedule(lastAt.current + delay - Date.now());
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      alive = false;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [enabled, delay]);
}
const DOT_TONE = { emerald: "emerald", rose: "rose", amber: "amber", sky: "slate", slate: "slate" };

/**
 * The setup page's sync status (replaces "Sync history"): one line per enabled document kind
 * from the project detail, and a Note in words only when something needs doing. A failing kind's
 * "since" comes from its recent runs (`canSeeRuns`: the runs route's `manage_members`).
 * `onOpenRecentSyncs` (Admins only) links to Admin -> Server -> Recent syncs. `onRefresh` (the
 * page's project re-read) is polled: every minute, every 15 s while a sync runs; paused while
 * the tab is hidden.
 */
export default function SyncStatusLine({ api, project, canSeeRuns = false, onOpenRecentSyncs, onRefresh }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), TICK_MS);
    return () => clearInterval(t);
  }, []);

  const lines = kindStatuses(project, now);
  const running = lines.some((l) => l.status.state === "running");
  usePolling(onRefresh, running ? RUNNING_REFRESH_MS : REFRESH_MS, () => setNow(new Date()));
  // the failing kinds and their errors: a change refetches their runs
  const failingKey = lines
    .filter((l) => l.status.state === "failing")
    .map((l) => `${l.kind}:${l.status.reason}`)
    .join("|");
  const [since, setSince] = useState({}); // kind -> failingSince(...) result

  useEffect(() => {
    if (!canSeeRuns || !failingKey) return undefined;
    let alive = true;
    const kinds = failingKey.split("|").map((part) => part.split(":")[0]);
    for (const kind of kinds) {
      fetchKindRuns(api, kind, { timeoutMs: TIMEOUT_MS }).then(
        (res) => alive && setSince((s) => ({ ...s, [kind]: failingSince(res?.runs) })),
        () => {} // the line still says the sync fails; only the "since" is missing
      );
    }
    return () => {
      alive = false;
    };
  }, [api, canSeeRuns, failingKey]);

  if (!enabledKinds(project).length) return null;
  const many = lines.length > 1;
  const problems = lines.filter((l) => l.status.actionable);
  const showLink = !!onOpenRecentSyncs && lines.some((l) => ["failing", "behind", "full_overdue"].includes(l.status.state));

  return (
    <Block id="sync-status" title="Sync" description="How current this project's copy of ACC is.">
      <div className="flex flex-col gap-3" aria-live="polite">
        <Facts
          rows={lines.map(({ kind, status }) => ({
            label: many ? kindUi(kind).nounPlural : "Status",
            value: <StatusDot tone={DOT_TONE[status.tone] || "slate"}>{status.text}</StatusDot>,
          }))}
        />
        {problems.map(({ kind, status }) => {
          const when = status.state === "failing" ? failingText(since[kind], now) : null;
          return (
            <Note key={kind} tone={status.state === "failing" ? "error" : "warning"}>
              {many ? <span className="font-medium">{kindUi(kind).nounPlural}: </span> : null}
              {[when, status.reason].filter(Boolean).join(" ")}
            </Note>
          );
        })}
        {showLink ? (
          <div>
            <button
              type="button"
              className="text-sm font-medium text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
              onClick={onOpenRecentSyncs}
            >
              {RECENT_SYNCS_LINK}
            </button>
          </div>
        ) : null}
      </div>
    </Block>
  );
}
