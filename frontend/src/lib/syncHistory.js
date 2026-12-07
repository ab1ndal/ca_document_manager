// The setup page's "Sync history" (GET /projects/{id}/sync-runs, PM and Admin): one project's
// recent syncs in plain words. Errors are stable codes for PMs (raw ACC text reaches Admins only,
// and is never shown here either: `describeSyncError` words both).
import { describeSyncError } from "./setup.js";

export const SYNC_HISTORY_TITLE = "Sync history";
export const SYNC_HISTORY_DESCRIPTION = "This project's recent syncs with ACC, newest first.";
export const PAGE_SIZE = 10;

const KINDS = { incremental: "Changes only", full: "Full" };
const TRIGGERS = {
  scheduled: "Scheduled",
  manual: "Sync now",
  on_open: "Page opened",
  reconnect: "Reconnected",
  after_rules: "After a rule change",
  cli: "By an admin",
};

// a run cut short by a restart of the app: not a sync failure (the next sync picks it up)
export const STOPPED_TEXT = "Stopped (the app restarted)";

/** A run's result in words: "Done", "Done with warnings", "Failed", "Running", "Stopped (the app restarted)"... */
export function runResult(run) {
  if (run?.stopped) return STOPPED_TEXT;
  if (run?.status === "interrupted") return STOPPED_TEXT;
  return { ok: "Done", warning: "Done with warnings", error: "Failed", running: "Running", skipped: "Skipped" }[run?.status] ?? "Other";
}

/** One table row's words: {id, startedAt, kind, trigger, result, failed, why, changed}. */
export function runRow(run) {
  const result = runResult(run);
  const failed = result === "Failed"; // a stopped run reads neutral, never as a failure
  return {
    id: run.id,
    startedAt: run.startedAt,
    kind: KINDS[run.kind] ?? "Other",
    trigger: TRIGGERS[run.trigger] ?? "Other",
    result,
    failed,
    // why a run failed, in the app's words (a raw error is never shown)
    why: run.status === "error" ? describeSyncError(run.error || "sync_failed") : null,
    changed: Number.isFinite(run.changed) ? run.changed : null,
  };
}

/** GET the project's runs (`before`: the cursor of the next page). */
export function fetchProjectSyncRuns(api, { before = null, limit = PAGE_SIZE } = {}, opts = {}) {
  const q = new URLSearchParams({ limit: String(limit) });
  if (before !== null && before !== undefined) q.set("before", String(before));
  return api.get(`/sync-runs?${q}`, opts);
}
