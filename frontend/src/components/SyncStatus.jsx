import React, { useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeRefresh, describeSynced } from "@/lib/syncStatus";

/**
 * One-line sync state: last ACC sync (PT), "Checking ACC…" while the background refresh runs,
 * refresh problems (never a blocking error), and Sync now (+ Full sync when `canFullSync`).
 */
export default function SyncStatus({ sync, refreshInfo, onSyncNow, canFullSync = false }) {
  const [starting, setStarting] = useState(false);
  const result = refreshInfo?.result;
  const problem = describeRefresh(result);
  const stale = !!sync?.stale;

  const run = async (mode) => {
    setStarting(true);
    try {
      await onSyncNow(mode);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600" aria-live="polite">
      <span className="flex items-center gap-1.5">
        <span className={`h-2 w-2 rounded-full ${problem || stale ? "bg-amber-400" : "bg-emerald-500"}`} aria-hidden="true" />
        {describeSynced(sync, result)}
      </span>
      {refreshInfo?.checking ? (
        <span className="flex items-center gap-1 text-sky-700">
          <RefreshCw className="h-3 w-3 animate-spin motion-reduce:animate-none" aria-hidden="true" /> Checking ACC for updates…
        </span>
      ) : null}
      {!refreshInfo?.checking && sync?.running ? <span className="text-sky-700">Sync running…</span> : null}
      {problem ? <span className="text-amber-700">{problem}</span> : null}
      {!problem && sync?.lastError ? (
        <span className="text-amber-700" title={sync.lastError}>Last sync error: {String(sync.lastError).slice(0, 80)}</span>
      ) : null}
      <Button variant="link" size="sm" className="text-xs text-sky-700" onClick={() => run("incremental")} disabled={starting} title="Check ACC for changes now">
        {starting ? "Starting…" : "Sync now"}
      </Button>
      {canFullSync ? (
        <Button variant="link" size="sm" className="text-xs text-slate-600" onClick={() => run("full")} disabled={starting} title="Re-read every RFI from ACC (slow)">
          Full sync
        </Button>
      ) : null}
    </div>
  );
}
