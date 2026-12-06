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
  submittals_unavailable: "Submittals can't be read for this ACC project — ask an admin",
  submittals_forbidden: "The ACC account can't read submittals — ask an admin",
  detail_failing: "Some submittal details didn't load — it will try again",
  identity_mismatch: "ACC account changed — ask an admin",
  kind_not_enabled: "Submittals are turned off for this project",
};

const UNKNOWN_REFRESH_ERROR = "ACC check failed — it will try again";
const warnedCodes = new Set();

/** Short text for the last views/refresh result (null when there is nothing to say). An unknown
 * error code is never shown (raw codes mean nothing to users): generic text, the code goes to the
 * console once. */
export function describeRefresh(result) {
  if (!result) return null;
  if (result.error) {
    const known = REFRESH_ERRORS[result.error];
    if (known) return known;
    const code = String(result.error).slice(0, 120);
    if (!warnedCodes.has(code)) {
      warnedCodes.add(code);
      console.warn("Unknown ACC refresh error code:", code);
    }
    return UNKNOWN_REFRESH_ERROR;
  }
  if (result.done === false) return "ACC check still running — showing current data";
  return null;
}

/** "Synced with ACC <PT time>" from the refresh result or the view's SyncHealth. */
export function describeSynced(sync, result) {
  const at = result?.syncedAt || sync?.lastIncrementalSuccessAt || null;
  return at ? `Synced with ACC ${formatDateTime(at)}` : "Not synced yet";
}
