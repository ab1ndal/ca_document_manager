import { formatDateTime } from "./dates.js";

const REFRESH_ERRORS = {
  full_sync_required: "ACC needs a full sync — ask an admin",
  acc_disconnected: "ACC disconnected — ask an admin",
  db_unavailable: "Database unavailable",
  fenced: "Sync was superseded by a newer connection",
  platform_project_changed: "ACC project changed — refresh again shortly",
  sync_failed: "ACC check didn't finish — it will try again",
  timeout: "ACC check timed out",
  offline: "Can't reach the server",
  unavailable: "ACC check unavailable",
};

/** Short text for the last views/refresh result (null when there is nothing to say). */
export function describeRefresh(result) {
  if (!result) return null;
  if (result.error) {
    const known = REFRESH_ERRORS[result.error];
    return known ?? `ACC check failed: ${String(result.error).slice(0, 120)}`;
  }
  if (result.done === false) return "ACC check still running — showing current data";
  return null;
}

/** "Synced with ACC <PT time>" from the refresh result or the view's SyncHealth. */
export function describeSynced(sync, result) {
  const at = result?.syncedAt || sync?.lastIncrementalSuccessAt || null;
  return at ? `Synced with ACC ${formatDateTime(at)}` : "Not synced yet";
}
