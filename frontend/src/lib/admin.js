// Firm admin portal (`?page=admin`): requests, words and URL state. Screens never show ids,
// codes or raw ACC text (Admins get raw sync errors only under "Technical detail").
import { ConflictError, TimeoutError } from "./api.js";
import { formatDateTime, formatFileStamp } from "./dates.js";
import { describeSyncError } from "./setup.js";

const TZ = "America/Los_Angeles";
export const ADMIN_PAGE = "admin";
export const AUDIT_EXPORT_TIMEOUT_MS = 180000; // > the server's 60 s export budget + a 50 MB transfer
export const OVERVIEW_POLL_MS = 60000;

// ------------------------------------------------------------------ requests

export const fetchOverview = (api, { signal } = {}) => api.get("/api/admin/overview", { signal });
export const fetchCoverage = (api, { signal } = {}) => api.get("/api/admin/coverage", { signal });
export const fetchProjectStatus = (api, pid, { signal } = {}) =>
  api.get(`/api/admin/projects/${encodeURIComponent(pid)}/status`, { signal });
/** Clear the back-off of one kind's scheduled sync (RFIs when `kind` is left out). */
export const clearBackoff = (api, pid, kind = "rfi") =>
  api.post(`/api/admin/projects/${encodeURIComponent(pid)}/backoff/clear${kind && kind !== "rfi" ? `?kind=${encodeURIComponent(kind)}` : ""}`, {});
export const warmViews = (api, pid) =>
  api.post(`/api/admin/projects/${encodeURIComponent(pid)}/prewarm`, {});
export const startSync = (api, pid, mode) => api.forProject(pid).post("/sync", { mode });
export const fetchSettings = (api, { signal } = {}) => api.get("/api/admin/settings", { signal });
export const fetchServer = (api, { signal } = {}) => api.get("/api/admin/server", { signal });
export const fetchAuditFacets = (api, { signal } = {}) => api.get("/api/admin/audit/facets", { signal });

export function fetchAudit(api, filters, cursor = null, { signal } = {}) {
  const qs = auditQuery(filters, cursor);
  return api.get(`/api/admin/audit${qs ? `?${qs}` : ""}`, { signal });
}

export function fetchAuditCount(api, filters, { signal } = {}) {
  const qs = auditQuery(filters);
  return api.get(`/api/admin/audit/count${qs ? `?${qs}` : ""}`, { signal });
}

const MB = 1024 * 1024;
const mb = (bytes) => `${Math.max(1, Math.round(bytes / MB))} MB`;
const count = (n) => Number(n || 0).toLocaleString("en-US");

/** Words for a refused audit export (409 `audit_export_too_large`). */
export function describeExportTooLarge(body) {
  if (body?.bytes != null && body?.byteCap != null) {
    return `These entries are too large to export at once (about ${mb(body.bytes)}; limit ${mb(body.byteCap)}); narrow the dates or filters.`;
  }
  return `${count(body?.count)} entries match; narrow the dates or filters (limit ${count(body?.cap)}).`;
}

/**
 * Download the matching rows as CSV. Resolves to the file name; rejects with an Error whose
 * `message` is the words to show (too large, timeout) or the original error.
 */
export async function downloadAuditCsv(api, filters, { save = saveBlob } = {}) {
  const qs = auditQuery(filters);
  let blob;
  try {
    blob = await api.blob(`/api/admin/audit/export${qs ? `?${qs}` : ""}`, { timeoutMs: AUDIT_EXPORT_TIMEOUT_MS });
  } catch (e) {
    if (e instanceof ConflictError && e.body?.error === "audit_export_too_large") {
      const err = new Error(describeExportTooLarge(e.body));
      err.worded = true;
      throw err;
    }
    if (e instanceof TimeoutError) {
      const err = new Error("The export took too long; narrow the dates or filters.");
      err.worded = true;
      throw err;
    }
    throw e;
  }
  const name = `activity-log-${formatFileStamp()}.csv`;
  save(blob, name);
  return name;
}

function saveBlob(blob, filename) {
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// ------------------------------------------------------------------ audit filters

const tzParts = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function offsetMs(t) {
  const p = Object.fromEntries(tzParts.formatToParts(new Date(t)).map((x) => [x.type, Number(x.value)]));
  return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - t;
}

/** UTC instant of Pacific midnight starting `ymd` ("YYYY-MM-DD"); null for anything else. */
function ptMidnight(ymd, addDays = 0) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd || "");
  if (!m) return null;
  const local = Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + addDays);
  let t = local - offsetMs(local);
  t = local - offsetMs(t); // the offset at the answer, not the guess (DST days)
  return new Date(t).toISOString();
}

/** Pacific calendar days -> `{since, until}` UTC ISO; `until` is exclusive (the next PT midnight). */
export function ptDayBounds(fromDate, toDate) {
  return { since: ptMidnight(fromDate), until: ptMidnight(toDate, 1) };
}

/** The audit routes' query string; empty filters are left out. */
export function auditQuery(filters = {}, cursor = null) {
  const p = new URLSearchParams();
  if (filters.project) p.set("project", filters.project);
  for (const a of filters.actions || []) if (a) p.append("action", a);
  if (filters.by) p.set("by", filters.by);
  const { since, until } = ptDayBounds(filters.from, filters.to);
  if (since) p.set("since", since);
  if (until) p.set("until", until);
  if (cursor) p.set("cursor", cursor);
  return p.toString();
}

export const hasFilters = (f = {}) => !!(f.project || f.actions?.length || f.by || f.from || f.to);

// ------------------------------------------------------------------ URL state

export const ADMIN_TABS = ["projects", "people", "activity", "settings", "server"];
// `who`: a one-shot search on the People tab ("Open in the NYA list" from project setup)
const FILTER_KEYS = ["tab", "logProject", "action", "by", "from", "to", "who"];

/**
 * `{tab, filters, who}` from the URL (`?page=admin&tab=activity&logProject=...&action=...`;
 * `?tab=people&who=<name>` opens the NYA list searching for that person).
 */
export function readAdminLocation(search = window.location.search) {
  const q = new URLSearchParams(search);
  const tab = ADMIN_TABS.includes(q.get("tab")) ? q.get("tab") : "projects";
  return {
    tab,
    filters: {
      project: q.get("logProject") || "",
      actions: q.getAll("action").filter(Boolean),
      by: q.get("by") || "",
      from: q.get("from") || "",
      to: q.get("to") || "",
    },
    who: tab === "people" ? (q.get("who") || "").slice(0, 100) : "",
  };
}

/** Write the URL that opens the People tab searching for `who` (read once when the page opens). */
export function writePeopleLink(who = "") {
  const url = new URL(window.location.href);
  for (const k of FILTER_KEYS) url.searchParams.delete(k);
  url.searchParams.set("tab", "people");
  if (who) url.searchParams.set("who", who);
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

/** Write the tab and (Activity log) filters into the URL, no history entry. */
export function writeAdminLocation(tab, filters = {}) {
  const url = new URL(window.location.href);
  for (const k of FILTER_KEYS) url.searchParams.delete(k);
  if (tab && tab !== "projects") url.searchParams.set("tab", tab);
  if (tab === "activity") {
    if (filters.project) url.searchParams.set("logProject", filters.project);
    for (const a of filters.actions || []) url.searchParams.append("action", a);
    if (filters.by) url.searchParams.set("by", filters.by);
    if (filters.from) url.searchParams.set("from", filters.from);
    if (filters.to) url.searchParams.set("to", filters.to);
  }
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

/** Drop the portal's params (leaving the page). */
export const clearAdminLocation = () => writeAdminLocation("projects", {});

// ------------------------------------------------------------------ health words

/** The §2.2 badge table: state -> icon name (lucide), label, tone, sort rank. */
export const HEALTH_STATES = {
  error: { icon: "CircleAlert", label: "Sync failed", tone: "red", rank: 0 },
  backoff: { icon: "PauseCircle", label: "Paused", tone: "amber", rank: 1 },
  disconnected: { icon: "PlugZap", label: "ACC disconnected", tone: "red", rank: 2 },
  stale: { icon: "Clock", label: "Out of date", tone: "amber", rank: 3 },
  not_syncable: { icon: "Settings2", label: "Not set up", tone: "slate", rank: 4 },
  running: { icon: "Loader", label: "Syncing", tone: "sky", rank: 5 },
  off_hours: { icon: "Moon", label: "Waiting for 06:00 PT", tone: "slate", rank: 6 },
  ok: { icon: "Check", label: "Up to date", tone: "emerald", rank: 7 },
};
const UNKNOWN = { icon: "CircleHelp", label: "Unknown state", tone: "slate", rank: 8 };
export const NEEDS_ATTENTION = new Set(["error", "backoff", "disconnected", "stale"]);
export const healthInfo = (state) => HEALTH_STATES[state] ?? UNKNOWN;

const NOT_SYNCABLE = {
  archived: "archived",
  no_platform_project: "no platform project picked",
  not_connected: "ACC not connected",
  not_identified: "ACC account not confirmed",
};

const hourText = (h) => `${String(Number(h) || 0).padStart(2, "0")}:00 PT`;

/** Pacific "MM/DD/YYYY h:mm AM PT"; "" for nothing. */
export const ptText = (value) => (value ? formatDateTime(value) : "");

/** "Paused after 3 failed syncs: tries again in ~40 min". */
export function describeBackoff(failures, skipTicks, everySeconds) {
  const n = Number(failures || 0);
  const head = `Paused after ${n} failed ${n === 1 ? "sync" : "syncs"}`;
  const ticks = Number(skipTicks || 0);
  const every = Number(everySeconds || 0);
  if (ticks > 0 && every > 0) return `${head}: tries again in ~${Math.max(1, Math.round((ticks * every) / 60))} min`;
  return `${head}: tries again at the next scheduled sync`;
}

/**
 * `{state, label, detail, tone, icon}` for an overview row. `detail` is a sentence (never a
 * code); `everySeconds` / `startHour` come from the overview's scheduler.
 */
export function describeHealth(row, { everySeconds = null, startHour = 6 } = {}) {
  const state = row?.health?.state;
  const info = healthInfo(state);
  let label = info.label;
  let detail = "";
  switch (state) {
    case "error":
      detail = describeSyncError(row.lastError || "sync_failed");
      break;
    case "backoff":
      detail = describeBackoff(row.scheduler?.failures, row.scheduler?.skipTicks, everySeconds);
      break;
    case "disconnected": {
      const since = ptText(row.health?.frozenSince);
      label = since ? `ACC disconnected: data frozen since ${since}` : "ACC disconnected";
      detail = "The ACC sign-in stopped working. Reconnect on the project's setup page.";
      break;
    }
    case "stale":
      detail = "The last successful sync is older than expected.";
      break;
    case "not_syncable": {
      const reason = NOT_SYNCABLE[row.health?.reason];
      label = reason ? `Not set up: ${reason}` : "Not set up";
      break;
    }
    case "running":
      detail = "A sync is running now.";
      break;
    case "off_hours":
      label = `Waiting for ${hourText(startHour)}`;
      detail = "Scheduled syncs run during the working day only.";
      break;
    case "ok":
      break;
    default:
      label = UNKNOWN.label;
      detail = "This server reported a state this page doesn't know. Reload the page.";
  }
  return { state, label, detail, tone: info.tone, icon: info.icon };
}

/** Section names of the other document kinds in the admin views. */
export const KIND_SYNC_NAMES = { submittal: "Submittals" };

/**
 * `{label, tone}` for another kind's sync (an overview row's or the status sheet's
 * `kinds[kind]`: `{health, scheduler, coordinator}`): running, first read, paused, failed,
 * never synced, synced. Words only, never a code.
 */
export function describeKindSync(k, { everySeconds = null } = {}) {
  const coord = k?.coordinator || {};
  const sched = k?.scheduler || {};
  const health = k?.health || {};
  if (coord.running || health.running) return { label: "Syncing now", tone: "sky" };
  if (coord.firstReadRunning) return { label: "First full read running", tone: "sky" };
  if (Number(sched.failures || 0) > 0) {
    return { label: describeBackoff(sched.failures, sched.skipTicks, everySeconds), tone: "amber" };
  }
  if (health.lastError) return { label: describeSyncError(health.lastError), tone: "red" };
  const at = health.lastIncrementalSuccessAt || health.lastFullSuccessAt;
  if (!at) return { label: "Not synced yet", tone: "slate" };
  return { label: `Synced ${ptText(at)}`, tone: "slate" };
}

/** "2 need attention · 5 up to date" from the overview rows. */
export function healthSummary(rows = []) {
  const states = rows.map((r) => r?.health?.state);
  const attention = states.filter((s) => NEEDS_ATTENTION.has(s)).length;
  const ok = states.filter((s) => s === "ok").length;
  const parts = [];
  if (attention) parts.push(`${attention} ${attention === 1 ? "needs" : "need"} attention`);
  parts.push(`${ok} up to date`);
  return parts.join(" · ");
}

/** Problems first (§2.2 order), then by name. */
export function sortProblemsFirst(rows = []) {
  return [...rows].sort((a, b) => {
    const d = healthInfo(a?.health?.state).rank - healthInfo(b?.health?.state).rank;
    if (d) return d;
    return (a?.name || "").localeCompare(b?.name || "", "en", { sensitivity: "base" });
  });
}

/** The ACC column: "Connected as Jo Doe" (Admins), "Connected", "Not connected", ... */
export function describeAcc(row, { admin = false } = {}) {
  const reason = row?.health?.reason;
  if (reason === "no_platform_project") return "No platform project picked";
  if (reason === "not_identified") return "Connected, account not confirmed";
  if (!row?.connected) return "Not connected";
  if (admin && row.account?.name) return `Connected as ${row.account.name}`;
  return "Connected";
}

/** Words for the Warm views now answer. */
export function describeWarm(result) {
  if (result?.kicked) return "Warming the views in the background.";
  if (result?.reason === "nothing_to_warm") {
    return "Nothing to warm yet: nobody has opened this project's views since the server started.";
  }
  return "The views could not be warmed.";
}

/** Words for the Clear back-off answer. */
export function describeClear(result) {
  if (result?.cleared) {
    const n = Number(result.failures || 0);
    return `Back-off cleared after ${n} failed ${n === 1 ? "sync" : "syncs"}; the next scheduled sync runs as usual.`;
  }
  return "Nothing to clear: this project is not paused.";
}

/** Words for a Sync now / Full sync answer. */
export function describeSyncStart(result, mode) {
  if (!result?.started) return "Already syncing: the running sync carries on.";
  return mode === "full" ? "Full sync started." : "Sync started.";
}

const ACTION_ERRORS = {
  scheduler_off: "The scheduler is off on this server, so there is no back-off to clear.",
  prewarm_off: "View warm-up is turned off on this server.",
  not_syncable: "This project can't sync yet, so there is nothing to warm.",
  sync_running: "A sync is running — try again in a minute.",
  acc_disconnected: "The ACC connection has expired — reconnect on the setup page.",
};

/** Words for a failed portal request (never a code). */
export function describeAdminError(err, what = "this") {
  if (err?.worded) return err.message;
  const code = err?.body?.error;
  if (code && ACTION_ERRORS[code]) return ACTION_ERRORS[code];
  if (err instanceof TimeoutError) return `Loading ${what} took too long.`;
  if (err?.status === 0) return "Can't reach the server.";
  if (err?.status === 403) return "You don't have access to this.";
  if (err?.status === 404) return "This project no longer exists.";
  if (err?.status === 503) return "The database is unavailable right now.";
  return `Couldn't load ${what}.`;
}

/** An epoch-seconds time (warm-up stats) as Pacific text. */
export const epochText = (seconds) => (seconds ? ptText(new Date(Number(seconds) * 1000)) : "");

/** "3 h 12 min" / "45 min" / "20 s". */
export function formatUptime(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d} d ${h} h`;
  if (h) return `${h} h ${m} min`;
  if (m) return `${m} min`;
  return `${s} s`;
}

/** "06:00 PT to 20:00 PT" for a `[start, end]` pair of Pacific hours. */
export function hoursText(pair) {
  if (!Array.isArray(pair) || pair.length !== 2) return "";
  return `${hourText(pair[0])} to ${hourText(pair[1])}`;
}

export const formatCount = count;

// ------------------------------------------------------------------ coverage

export const COVERAGE_FIELDS = [
  ["historyUnread", "History not read"],
  ["goneFromAcc", "Gone from ACC"],
  ["detailWaiting", "Closed, waiting for a re-read"],
  ["ungrouped", "Live RFIs in no group"],
  ["historyInaccessible", "Not visible to the ACC account"],
];

const NOT_AVAILABLE = { archived: "archived", not_syncable: "not set up to sync" };

/** One line for the table cell: "Not available: archived", "Couldn't read", "–" or the counts. */
export function coverageText(cov) {
  if (!cov) return "Couldn't read";
  if (cov.notAvailable) return `Not available: ${NOT_AVAILABLE[cov.notAvailable] ?? "not set up to sync"}`;
  if (cov.error) return "Couldn't read";
  const parts = COVERAGE_FIELDS.filter(([k]) => Number(cov[k]) > 0).map(([k, label]) => `${label} ${cov[k]}`);
  return parts.length ? parts.join(" · ") : "–";
}


// ---------------------------------------------------------------- operations (Server tab)

export const fetchSyncRuns = (api, { project = null, kind = null, before = null } = {}, { signal } = {}) => {
  const q = new URLSearchParams();
  if (project) q.set("project", project);
  if (kind) q.set("kind", kind);
  if (before != null) q.set("before", String(before));
  const s = q.toString();
  return api.get(`/api/admin/sync-runs${s ? `?${s}` : ""}`, { signal });
};
export const fetchSyncRun = (api, id, { signal } = {}) =>
  api.get(`/api/admin/sync-runs/${encodeURIComponent(id)}`, { signal });
export const fetchSyncSummary = (api, { signal } = {}) => api.get("/api/admin/sync-runs/summary", { signal });

/** "412 ms" / "1.2 s" / "1 min 35 s"; "–" when unknown. */
export function formatDuration(ms) {
  if (ms === null || ms === undefined || !Number.isFinite(Number(ms))) return "–";
  const v = Math.max(0, Number(ms));
  if (v < 1000) return `${Math.round(v)} ms`;
  if (v < 60000) return `${(v / 1000).toFixed(1)} s`;
  const s = Math.round(v / 1000);
  return `${Math.floor(s / 60)} min ${s % 60} s`;
}

/** "just now" / "12 min ago" / "3 h ago" / "2 d ago" (pair with `ptText` in a `title`). */
export function relativeAge(value, now = new Date()) {
  if (!value) return "";
  const t = new Date(value).getTime();
  if (!Number.isFinite(t)) return "";
  const s = Math.max(0, Math.round((now.getTime() - t) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

/** Request routes for one window (`hour` = the last hour, `start` = since the server started),
 * slowest p95 first; in the hour window a route without a request then is left out. */
export function routesByP95(routes = [], window = "hour") {
  const rows = window === "hour"
    ? routes.filter((r) => r.hour?.n).map((r) => ({ ...r, ...r.hour }))
    : routes.map((r) => ({ ...r }));
  return rows.sort((a, b) => (b.p95_ms ?? -1) - (a.p95_ms ?? -1));
}

const RUN_STATUS = { ok: "Done", warning: "Done with warnings", error: "Failed", running: "Running", skipped: "Skipped" };
/** A sync run's status in words; a run whose heartbeat stopped never reads "Running". */
export const syncRunStatus = (run) => (run?.stopped ? "Stopped (no heartbeat)" : RUN_STATUS[run?.status] ?? "Other");

const addDays = (ymd, n) => {
  const d = new Date(`${ymd}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};

/** The 14-day summary as one row per Pacific day (newest first) with each project's full-sync
 * cell, or null for a day without a full run (shown "No full sync", never 0). */
export function fullSyncDays(summary) {
  const rows = summary?.rows || [];
  const names = new Map();
  for (const r of rows) if (!names.has(r.projectId)) names.set(r.projectId, r.projectName || "Unnamed project");
  const projects = [...names].map(([id, name]) => ({ id, name })).sort((a, b) => a.name.localeCompare(b.name));
  const first = String(summary?.since || "").slice(0, 10);
  const count = Number(summary?.days) || 0;
  const full = new Map(rows.filter((r) => r.kind === "full").map((r) => [`${r.projectId} ${r.day}`, r]));
  const days = [];
  if (/^\d{4}-\d{2}-\d{2}$/.test(first)) {
    for (let i = count - 1; i >= 0; i -= 1) {
      const day = addDays(first, i);
      days.push({ day, cells: Object.fromEntries(projects.map((p) => [p.id, full.get(`${p.id} ${day}`) ?? null])) });
    }
  }
  return { projects, days };
}

// ---- RFI response numbers across projects (GET /api/admin/responses; the dashboard's headline)

export const fetchResponses = (api, { signal } = {}) => api.get("/api/admin/responses", { signal });

const NOT_AVAILABLE_WORDS = {
  archived: "Not available: archived",
  rfis_off: "Not available: RFIs turned off",
  no_platform_project: "Not available: no ACC project chosen",
  never_connected: "Not available: ACC never connected",
};
export const describeNotAvailable = (reason) => NOT_AVAILABLE_WORDS[reason] ?? "Not available";
export const PREPARING_TEXT = "Preparing: open the project's dashboard or Retry in a minute";
export const NO_PM_TEXT = "No PM listed";

/** `?view=numbers` on the admin page (Admins' Projects tab toggle). */
export function readNumbersView(search = window.location.search) {
  return new URLSearchParams(search).get("view") === "numbers";
}
export function writeNumbersView(on) {
  const url = new URL(window.location.href);
  if (on) url.searchParams.set("view", "numbers");
  else url.searchParams.delete("view");
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

/** "RFI numbers as of 12/04/2026 12:03 PM PT (last 26 weeks)": the oldest row's time. */
export function responsesAsOf(rows = [], weeks = 26) {
  const times = rows.map((r) => r.asOf).filter(Boolean).sort();
  return times.length ? `RFI numbers as of ${formatDateTime(times[0])} (last ${weeks} weeks)` : `RFI numbers (last ${weeks} weeks)`;
}

/** Words of one numbers row's cells (null numbers -> "—" with a reason, never 0 or 0%). */
export function describeResponseRow(row) {
  const days = (n) => (n == null ? "—" : `${n} business day${n === 1 ? "" : "s"}`);
  const waiting = row.answeredWaitingOnOthers || 0;
  const ot = row.onTime;
  const rate = ot && typeof ot.rate === "number" ? `${Math.round(ot.rate * 100)}%` : null;
  return {
    awaiting: row.awaitingNya == null ? "—" : String(row.awaitingNya),
    awaitingSub: waiting ? `+${waiting} answered, waiting on others` : "",
    overdue: row.overdue ? `${row.overdue} overdue` : "—",
    overdueTitle: `Due today: ${row.dueToday ?? 0}`,
    oldest: days(row.oldestAgeDays),
    onTime: rate ? `${rate} · ${ot.onTime} of ${ot.onTime + ot.late}` : "—",
    onTimeReason: rate ? (ot.noDueDate ? `${ot.noDueDate} had no due date` : "") : ot === null ? "Responses can't be counted (ACC account)" : "No answers with a due date in this period",
    median: row.medianDays == null ? "—" : `${days(row.medianDays)} · from ${row.responses} response${row.responses === 1 ? "" : "s"}`,
    medianReason: row.medianDays == null ? "No responses in this period" : "",
    received: row.received ? String(row.received) : "—",
    pms: row.pms?.length ? row.pms.join(", ") : NO_PM_TEXT,
  };
}
