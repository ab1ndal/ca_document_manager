import { formatDateTime } from "./dates.js";
import { DEFAULT_KIND } from "./itemKinds.js";
import { enabledKinds } from "./kindLocation.js";
import { describeSyncError } from "./setup.js";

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

// ------------------------------------------------------------------ setup's sync status line
// One line per enabled document kind on the setup page (replaces "Sync history"): read from the
// project detail only (`sync` for the first kind, `kinds.<kind>` for the others), words only,
// never codes or ACC text. When a kind's last sync failed, `failingSince` reads the first page
// of its runs (`GET /sync-runs?kind=<kind>&limit=20`) to say since when.

export const RECENT_SYNCS_LINK = "See recent syncs";
export const FAILING_RUNS_LIMIT = 20;

const MIN = 60_000;
const STALE_INCREMENTAL_MS = 30 * MIN; // store.STALE_INCREMENTAL_SECONDS
const STALE_FULL_MS = 36 * 60 * MIN; // store.STALE_FULL_SECONDS
const SYNC_HOURS = [6, 20]; // store.INCREMENTAL_SYNC_HOURS, Pacific
const HOURS_TEXT = "6:00 AM to 8:00 PM PT";

const ptParts = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Los_Angeles", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const ptTimeFmt = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Los_Angeles", hour: "numeric", minute: "2-digit", hour12: true,
});

const toDate = (v) => {
  if (!v) return null;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? null : d;
};
const pt = (d) => Object.fromEntries(ptParts.formatToParts(d).map((x) => [x.type, x.value]));
const ptDay = (d) => {
  const p = pt(d);
  return `${p.year}-${p.month}-${p.day}`;
};

/** "2:14 AM PT" when it is today (Pacific), else the full Pacific date and time. */
export function ptWhen(value, now = new Date()) {
  const d = toDate(value);
  if (!d) return "";
  if (ptDay(d) === ptDay(now)) return `${ptTimeFmt.format(d).replace(/\s/g, " ")} PT`;
  return formatDateTime(d.toISOString());
}

/** "just now" / "6 min ago" / "3 h ago" / "2 days ago". */
export function ago(value, now = new Date()) {
  const d = toDate(value);
  if (!d) return "";
  const s = Math.max(0, Math.round((now.getTime() - d.getTime()) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  const days = Math.floor(s / 86400);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

/**
 * Whether the quick (incremental) check is behind, as the server's `store.incremental_stale`:
 * inside the sync hours (from 30 min after they open) older than 30 min; outside them measured
 * from the last close of the window, so quiet nights never read as behind. `inHours`: the
 * hours are running now.
 */
export function incrementalBehind(lastOk, now = new Date()) {
  const p = pt(now);
  const mins = Number(p.hour) * 60 + Number(p.minute);
  const [start, end] = SYNC_HOURS;
  const inHours = mins >= start * 60 + 30 && mins < end * 60;
  const last = toDate(lastOk);
  if (!last) return { behind: true, inHours };
  if (inHours) return { behind: now.getTime() - last.getTime() > STALE_INCREMENTAL_MS, inHours };
  // minutes since the last 8:00 PM PT (a DST night is off by an hour at most)
  const sinceClose = mins >= end * 60 ? mins - end * 60 : mins + (24 - end) * 60;
  const close = now.getTime() - sinceClose * MIN;
  return { behind: close - last.getTime() > STALE_INCREMENTAL_MS, inHours };
}

/**
 * A kind's sync health from the project detail; null when absent. The detail's `sync` is the
 * structurally first kind's (DEFAULT_KIND), every other kind's is under `kinds.<kind>`.
 */
export function kindHealth(project, kind) {
  if (kind === DEFAULT_KIND) return project?.sync || null;
  return project?.kinds?.[kind] || null;
}

/**
 * One kind's status: `{state, tone, text, reason, actionable}`. States: `disconnected`,
 * `running`, `failing` (`reason` = the error in words), `never`, `behind`, `full_overdue`, `ok`,
 * `unknown`. `actionable`: someone has to do something (the setup rail's warning row).
 */
export function statusLine(health, { now = new Date(), connected = null } = {}) {
  if (connected === false) {
    return { state: "disconnected", tone: "rose", text: "Not syncing: ACC is disconnected.",
      reason: "Reconnect ACC to resume syncing.", actionable: true };
  }
  if (!health) return { state: "unknown", tone: "slate", text: "Sync status isn't available yet.", reason: null, actionable: false };
  if (health.running) return { state: "running", tone: "sky", text: "Syncing now…", reason: null, actionable: false };
  const inc = health.lastIncrementalSuccessAt || null;
  const full = health.lastFullSuccessAt || null;
  const checked = inc ? `last checked ${ago(inc, now)}` : "no quick check yet";
  if (health.lastError) {
    return { state: "failing", tone: "rose",
      text: inc || full ? `Sync failing: ${checked}.` : "Sync failing: not synced yet.",
      reason: describeSyncError(health.lastError), actionable: true };
  }
  if (!inc && !full) {
    return { state: "never", tone: "slate",
      text: "Not synced yet. The first sync runs once ACC is connected and the ACC project is chosen.",
      reason: null, actionable: false };
  }
  const fullText = full ? `nightly full check done ${ptWhen(full, now)}` : "nightly full check not done yet";
  if (!health.stale) {
    return { state: "ok", tone: "emerald", text: `Up to date: ${checked}; ${fullText}.`, reason: null, actionable: false };
  }
  const { behind, inHours } = incrementalBehind(inc, now);
  const fullFresh = !!full && now.getTime() - new Date(full).getTime() <= STALE_FULL_MS;
  if (behind || fullFresh) {
    const when = !inc ? "no quick check yet" : inHours ? `last checked ${ago(inc, now)}` : `no check since ${ptWhen(inc, now)}`;
    return { state: "behind", tone: "amber",
      text: `Behind: ${when}. Checks run every 10 minutes, ${HOURS_TEXT}.`, reason: null, actionable: false };
  }
  return { state: "full_overdue", tone: "amber",
    text: full
      ? `Behind on the nightly full check: ${checked}; the last full check finished ${ptWhen(full, now)}.`
      : `Behind on the nightly full check: ${checked}; no full check has finished yet.`,
    reason: null, actionable: false };
}

/**
 * `[{kind, status}]`, one per enabled kind (a kind that is off says nothing). ACC disconnected
 * counts only for a kind that synced before (a new project not yet connected is "not synced
 * yet", not a problem).
 */
export function kindStatuses(project, now = new Date()) {
  const disconnected = project?.connection?.connected === false;
  return enabledKinds(project).map((kind) => {
    const health = kindHealth(project, kind);
    const synced = !!(health?.lastIncrementalSuccessAt || health?.lastFullSuccessAt);
    return { kind, status: statusLine(health, { now, connected: disconnected && synced ? false : null }) };
  });
}

/**
 * Since when a kind's syncs fail, from its runs (newest first): the oldest failed run after the
 * newest finished one (`ok` / `warning`); stopped, skipped and running runs are neutral.
 * `{since, count, more}` (`more`: no finished run on a full page (`limit` runs, the fetch's
 * limit), so it may fail for longer; a shorter page is the whole history), or null when the
 * newest finished run is no failure.
 */
export function failingSince(runs, limit = FAILING_RUNS_LIMIT) {
  let since = null;
  let count = 0;
  for (const r of runs || []) {
    if (!r || r.stopped || r.status === "running") continue;
    if (r.status === "ok" || r.status === "warning") return since ? { since, count, more: false } : null;
    if (r.status === "error") {
      since = r.startedAt || since;
      count += 1;
    }
  }
  return since ? { since, count, more: (runs?.length || 0) >= limit } : null;
}

/** "Failing since 8:10 AM PT." / "Failing for the last 20 syncs or more." */
export function failingText(f, now = new Date()) {
  if (!f) return null;
  if (f.more) return `Failing for the last ${f.count} ${f.count === 1 ? "sync" : "syncs"} or more.`;
  return `Failing since ${ptWhen(f.since, now)}.`;
}

/** GET one kind's recent runs (always with `?kind=`: without it the route means RFIs, 404 when off). */
export function fetchKindRuns(api, kind, opts = {}) {
  return api.get(`/sync-runs?kind=${encodeURIComponent(kind)}&limit=${FAILING_RUNS_LIMIT}`, opts);
}
