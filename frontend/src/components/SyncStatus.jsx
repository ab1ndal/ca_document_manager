import React, { useState } from "react";
import { MoreHorizontal, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { describeSyncError } from "@/lib/setup";
import { describeRefresh, describeSynced } from "@/lib/syncStatus";
import { useItemKind } from "@/hooks/useItemKind";

/**
 * One-line sync state: last ACC sync (PT), "Checking ACC…" while the background refresh runs,
 * refresh problems (never a blocking error), and Sync now (+ Full sync when `canFullSync`, in the
 * "More sync actions" menu and confirmed first: it re-reads every item and takes a while). `sync` is
 * the view response's own (the page's kind: a submittal page shows the submittal sync).
 */
export default function SyncStatus({ sync, refreshInfo, onSyncNow, canFullSync = false }) {
  const ui = useItemKind();
  const [starting, setStarting] = useState(false);
  const [confirmFull, setConfirmFull] = useState(false);
  const result = refreshInfo?.result;
  const problem = describeRefresh(result);
  const stale = !!sync?.stale;
  const synced = describeSynced(sync, result);
  const lastError = !problem && sync?.lastError ? describeSyncError(sync.lastError) : "";
  const statusTitle = [synced, problem || lastError].filter(Boolean).join(" · ");

  const run = async (mode) => {
    setStarting(true);
    try {
      await onSyncNow(mode);
    } finally {
      setStarting(false);
    }
  };

  return (
    // one line (the page's title row): the words shorten with an ellipsis, the buttons never
    <div className="flex min-w-0 items-center gap-x-3 text-xs text-slate-600">
      {/* Only the status text is announced; the buttons stay out of the live region. */}
      <span role="status" className="flex min-w-0 items-center gap-x-3 whitespace-nowrap" title={statusTitle}>
        <span className="flex min-w-0 items-center gap-1.5">
          <span className={`h-2 w-2 shrink-0 rounded-full ${problem || stale ? "bg-amber-400" : "bg-emerald-500"}`} aria-hidden="true" />
          <span className="truncate">{synced}</span>
        </span>
        {refreshInfo?.checking ? (
          <span className="flex items-center gap-1 text-sky-700">
            <RefreshCw className="h-3 w-3 animate-spin motion-reduce:animate-none" aria-hidden="true" /> Checking ACC for updates…
          </span>
        ) : null}
        {!refreshInfo?.checking && sync?.running ? <span className="text-sky-700">Sync running…</span> : null}
        {problem ? <span className="min-w-0 truncate text-amber-700">{problem}</span> : null}
        {lastError ? <span className="min-w-0 truncate text-amber-700">{lastError}</span> : null}
      </span>
      <Button variant="link" size="sm" className="h-auto shrink-0 px-0 text-xs text-sky-700" onClick={() => run("incremental")} disabled={starting} title="Check ACC for changes now">
        {starting ? "Starting…" : "Sync now"}
      </Button>
      {canFullSync ? (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" className="h-7 w-7 text-slate-600" disabled={starting} aria-label="More sync actions" title="More sync actions">
              <MoreHorizontal aria-hidden="true" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => setConfirmFull(true)} title={`Re-read every ${ui.countOne} from ACC (slow)`}>
              Full sync…
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
      {canFullSync ? (
        <Dialog open={confirmFull} onOpenChange={setConfirmFull}>
          <DialogContent role="alertdialog" className="max-w-md rounded-2xl border-slate-200 p-0">
            <DialogHeader className="px-6 pb-2 pt-5">
              <DialogTitle className="text-base">Run a full sync?</DialogTitle>
              <DialogDescription className="text-pretty text-slate-600">
                Re-reads every {ui.countOne} from ACC; can take a while.
              </DialogDescription>
            </DialogHeader>
            <DialogFooter className="gap-2 px-6 pb-5 pt-3">
              <Button type="button" variant="outline" onClick={() => setConfirmFull(false)}>
                Cancel
              </Button>
              <Button
                type="button"
                onClick={() => {
                  setConfirmFull(false);
                  run("full");
                }}
              >
                Start full sync
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      ) : null}
    </div>
  );
}
