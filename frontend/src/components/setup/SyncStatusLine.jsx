import React, { useEffect, useState } from "react";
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
const DOT_TONE = { emerald: "emerald", rose: "rose", amber: "amber", sky: "slate", slate: "slate" };

/**
 * The setup page's sync status (replaces "Sync history"): one line per enabled document kind
 * from the project detail, and a Note in words only when something needs doing. A failing kind's
 * "since" comes from its recent runs (`canSeeRuns`: the runs route's `manage_members`).
 * `onOpenRecentSyncs` (Admins only) links to Admin -> Server -> Recent syncs.
 */
export default function SyncStatusLine({ api, project, canSeeRuns = false, onOpenRecentSyncs }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), TICK_MS);
    return () => clearInterval(t);
  }, []);

  const lines = kindStatuses(project, now);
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
