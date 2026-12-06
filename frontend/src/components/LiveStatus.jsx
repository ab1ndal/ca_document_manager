import React, { useEffect, useState } from "react";
import { CloudOff } from "lucide-react";
import { LIVE_DOWN, LIVE_DOWN_TIP, LIVE_OK, LIVE_STOPPED, LIVE_TIP } from "@/lib/cellLocks";

/** Live updates down this long (reconnecting) are said in words; shorter drops stay quiet. */
export const LIVE_DOWN_AFTER_MS = 60000;
const DOWN = new Set(["connecting", "reconnecting"]);

/**
 * The live-updates line next to the sync status (useLiveView's `status`):
 * - live: a dot + "Live" (tooltip says what it means), outside any live region, so reconnects
 *   are never announced;
 * - connecting / reconnecting: nothing for a minute (no flicker), then "Live updates are off for
 *   now. Reconnecting…" in the polite status region;
 * - stopped: "Live updates stopped. Reload the page to resume." (same region);
 * - idle (no stream), hidden (hidden tab), off (switched off): nothing.
 */
export default function LiveStatus({ status }) {
  // each stretch of (re)connecting is one epoch; its timer marks it "long" after a minute, so
  // the connecting <-> reconnecting flips of one outage never restart the count
  const down = DOWN.has(status);
  const [track, setTrack] = useState({ down: false, epoch: 0 });
  if (track.down !== down) setTrack({ down, epoch: down ? track.epoch + 1 : track.epoch });
  const [lateEpoch, setLateEpoch] = useState(-1);
  useEffect(() => {
    if (!track.down) return undefined;
    const t = setTimeout(() => setLateEpoch(track.epoch), LIVE_DOWN_AFTER_MS);
    return () => clearTimeout(t);
  }, [track.down, track.epoch]);

  const longDown = down && track.down && lateEpoch === track.epoch;
  const text = status === "stopped" ? LIVE_STOPPED : longDown ? LIVE_DOWN : "";

  return (
    <span className="inline-flex items-center gap-2 text-xs">
      {status === "live" ? (
        <span className="inline-flex items-center gap-1.5 text-slate-600" title={LIVE_TIP}>
          <span className="h-1.5 w-1.5 rounded-full bg-emerald-600" aria-hidden="true" />
          {LIVE_OK}
        </span>
      ) : null}
      <span
        role="status"
        title={longDown ? LIVE_DOWN_TIP : undefined}
        className={text ? "inline-flex items-center gap-1.5 font-medium text-amber-800" : undefined}
      >
        {text ? (
          <>
            <CloudOff className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            {text}
          </>
        ) : null}
      </span>
    </span>
  );
}
