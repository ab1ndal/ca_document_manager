// Project setup helpers: client-side validation that mirrors the server's rules (the server
// still checks everything) and copy for the setup API's error codes. No raw ids or codes reach
// the UI.

import { AccDisconnectedError, ApiError, ForbiddenError, NotFoundError, TimeoutError } from "./api.js";

const PROJECT_ID_RE = /^[a-z0-9][a-z0-9-]{1,39}$/;
const RESERVED_IDS = new Set(["global"]); // the pre-projects connection row
const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s.]+$/;
const MAX_EMAIL_LENGTH = 254;

export const PROJECT_ROLES = [
  { value: "pm", label: "PM" },
  { value: "staff", label: "Staff" },
];

export const PROJECT_STATUSES = [
  { value: "setup", label: "Setting up" },
  { value: "active", label: "Active" },
  { value: "archived", label: "Archived" },
];

export const roleLabel = (role) => PROJECT_ROLES.find((r) => r.value === role)?.label ?? "Member";

export const INTEGRATION_REMINDER =
  "Before connecting, ask the owner's ACC account admin to add our app under Account Admin → Custom Integrations.";
export const RECONNECT_WARNING =
  "This project's scope uses the connected account. Signing in as a different account changes which RFIs are included.";
export const LOCKED_NOTE = "Locked — this project already has synced data.";

/** null when `id` is a valid new project id, else what to fix. */
export function validateProjectId(id) {
  const value = String(id ?? "").trim();
  if (!value) return "Enter a project ID.";
  if (value.length < 2) return "Use at least 2 characters.";
  if (value.length > 40) return "Use at most 40 characters.";
  if (!PROJECT_ID_RE.test(value)) {
    return "Use lowercase letters, numbers and hyphens, starting with a letter or number.";
  }
  if (RESERVED_IDS.has(value)) return "That ID is reserved — choose another.";
  return null;
}

/** null when `email` looks like an address (trimmed, any case), else what to fix. */
export function validateEmail(email) {
  const value = String(email ?? "").trim();
  if (!value) return "Enter an email address.";
  if (value.length > MAX_EMAIL_LENGTH || !EMAIL_RE.test(value)) return "Enter a valid email address.";
  return null;
}

const INITIALS_RE = /^[A-Z]{1,4}$/;
export const MAX_MEMBER_NAME_LENGTH = 200;

// The submittal settings saves (scope, tag sets, NYA parties) and the NYA-parties preview wait
// up to 60 s for the submittal sync lock, then re-derive within 30 s on the server
// (backend/app_conditions.py SUBMITTAL_SETTINGS_LOCK_WAIT + REDERIVE_BUDGET_SECONDS): their
// client deadline is above that sum plus network (pinned by test_settings_wait_fits_client_deadline).
export const SUBMITTAL_SETTINGS_TIMEOUT_MS = 120000;

// Document types (setup, Admins): turning Submittals on runs a read check against the source
// (the connected account and the first list page) before anything is stored.
export const ITEM_KINDS_TIMEOUT_MS = 60000;
export const DOCUMENT_TYPE_WORDS = {
  checking: "Checking ACC access...",
  on: "Submittals are on. The first read from ACC has started.",
  onQueued: "Submittals are on. The first read from ACC starts as soon as the running sync ends.",
  off: "Submittals are off. The submittals already read stay stored.",
  presetMissing: "Submittals are on, but the starting view could not be created; open Edit views to add one.",
  companyUnknown:
    "Only submittals assigned to the connected person are matched; add NYA's company or role in setup.",
  reading: (source) =>
    `Reading submittals from ${source || "the source"}. The first read takes a few minutes; the list fills in as it goes.`,
  ready: "Submittals are read. The RFIs / Submittals switch shows in the header.",
};

// Refusals of the read check and other answers of PUT /item-kinds, in words (never a code).
const ITEM_KINDS_CODES = {
  submittals_unavailable: "This ACC project doesn't support submittals (BIM 360 projects don't).",
  submittals_forbidden: "The connected ACC account can't read submittals.",
  submittals_check_failed: "ACC didn't answer the submittals check. Try again in a minute.",
  not_syncable: "Connect ACC and pick the ACC project first, then turn Submittals on.",
};

/** A failed Submittals switch in words. */
export function describeItemKindsError(err) {
  const code = err?.body?.error;
  if (code && ITEM_KINDS_CODES[code]) return ITEM_KINDS_CODES[code];
  return describeSetupError(err, "Couldn't change the document types. Try again.");
}

// The NYA company / role picker (PM, Admin). A save waits for the submittal sync lock, then
// re-reads every stored submittal: a client timeout may still have saved.
export const NYA_PARTIES_WORDS = {
  syncRunning: "Submittals are being read from ACC right now; your choice was not saved. Try again in a minute.",
  timeout: "The save may have gone through. Reload the page to check before trying again.",
  previewTimeout: "Counting what this changes took too long. Try again.",
  staleOptions: "The list changed since you opened it, so nothing was saved. It is reloaded: check your choice and save again.",
  staleSettings: "Someone else changed NYA's company or role since you opened it, so nothing was saved. It is reloaded: check and save again.",
};

const submittals = (n) => `${Number(n ?? 0).toLocaleString("en-US")} ${Number(n) === 1 ? "submittal" : "submittals"}`;

/** The confirmation before a save: what the preview counted. */
export const nyaPartiesConfirmText = ({ marked = 0, unmarked = 0 } = {}) =>
  `This marks ${submittals(marked)} as NYA's (${Number(unmarked ?? 0).toLocaleString("en-US")} unmarked). Save?`;

/** After a save: what it changed. */
export const nyaPartiesSavedText = ({ marked = 0, unmarked = 0 } = {}) =>
  `Saved. ${submittals(marked)} newly marked as NYA's, ${Number(unmarked ?? 0).toLocaleString("en-US")} unmarked.`;

/** A failed NYA-parties preview or save in words; `saving` = a save (a timeout may have saved). */
export function describeNyaPartiesError(err, { saving = false } = {}) {
  const code = err?.body?.error;
  if (code === "sync_running") return NYA_PARTIES_WORDS.syncRunning;
  if (code === "stale_options") return NYA_PARTIES_WORDS.staleOptions;
  if (code === "stale_settings") return NYA_PARTIES_WORDS.staleSettings;
  if (err instanceof TimeoutError) return saving ? NYA_PARTIES_WORDS.timeout : NYA_PARTIES_WORDS.previewTimeout;
  return describeSetupError(err, saving ? "Couldn't save NYA's company or role. Try again." : "Couldn't count what this changes. Try again.");
}

/** The "Seen with … · e.g. …" line under a picker option (names and numbers only). */
export function partyContext(option) {
  const seen = Array.isArray(option?.seenWith) ? option.seenWith.filter((x) => typeof x === "string" && x) : [];
  const examples = Array.isArray(option?.examples) ? option.examples.filter((x) => typeof x === "string" && x) : [];
  const parts = [];
  if (seen.length) parts.push(`Seen with ${seen.join(", ")}`);
  if (examples.length) parts.push(`e.g. ${examples.join(", ")}`);
  return parts.join(" · ");
}

/** Initials as stored: trimmed and uppercased. */
export const normalizeInitials = (value) => String(value ?? "").trim().toUpperCase();

/** null when `value` is 1–4 letters A–Z (any case, trimmed), else what to fix. */
export function validateInitials(value) {
  const v = normalizeInitials(value);
  if (!v) return "Enter initials.";
  if (!INITIALS_RE.test(v)) return "Use 1 to 4 letters, A to Z.";
  return null;
}

/**
 * What submitting the add-person form does for `existing` (the member with that email, or
 * undefined): "add" a new person; change their "role"; fill a missing "name" (the server only
 * fills an empty name, and sets initials from it); both ("role+name"); or "duplicate" when
 * nothing would change.
 */
export function addMemberIntent(existing, role, name) {
  if (!existing) return "add";
  const fillsName = !existing.name && !!String(name ?? "").trim();
  const changesRole = existing.role !== role;
  if (changesRole) return fillsName ? "role+name" : "role";
  return fillsName ? "name" : "duplicate";
}

/** A project id derived from a name ("Main Hospital — Phase 2" -> "main-hospital-phase-2"). */
export function suggestProjectId(name) {
  return String(name ?? "")
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "") // accents left as combining marks by NFKD
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+/, "")
    .slice(0, 40)
    .replace(/-+$/, "");
}

export const sameEmail = (a, b) => String(a ?? "").trim().toLowerCase() === String(b ?? "").trim().toLowerCase();

/** Whether `email` is the project's only PM (removing or demoting them leaves no PM). */
export function isLastPm(members, email) {
  const pms = (members || []).filter((m) => m.role === "pm");
  return pms.length === 1 && sameEmail(pms[0].email, email);
}

/**
 * What a role change costs, or null when it needs no confirmation: `lastPm` when it demotes
 * the project's only PM, `self` when a non-Admin PM demotes themselves (they lose setup).
 */
export function roleChangeWarnings(members, member, nextRole, me) {
  if (member?.role !== "pm" || nextRole === "pm") return null;
  const lastPm = isLastPm(members, member.email);
  const self = !me?.isAdmin && sameEmail(member.email, me?.upn);
  return lastPm || self ? { lastPm, self } : null;
}

/**
 * Whether the platform project can no longer be changed: the server's `platformProjectLocked`
 * (synced data exists; sent to Admins). Its 409 `platform_project_locked` stays authoritative.
 */
export function isPlatformLocked(project) {
  return project?.platformProjectLocked === true;
}

// Stored sync errors are either these codes or raw text that may hold ACC URLs or ids; raw
// text is never shown.
const SYNC_ERRORS = {
  acc_disconnected: "The ACC connection has expired — reconnect to resume syncing.",
  full_sync_required: "ACC needs a full sync. It will run on the next scheduled full sync.",
  platform_project_changed: "The ACC project changed during a sync. The next sync uses the new one.",
  fenced: "A newer connection replaced the one this sync was using.",
  db_unavailable: "The database was unavailable during the last sync.",
  sync_failed: "The last sync didn't finish. It will try again.",
  submittals_unavailable: "Submittals can't be read for this ACC project. Check that the Submittals tool is turned on in ACC.",
  submittals_forbidden: "The connected ACC account can't read submittals. Give it access to the Submittals tool in ACC.",
  detail_failing: "Most submittal details couldn't be read from ACC. It will try again.",
  identity_mismatch: "ACC answered for a different account than the one connected. Reconnect on the setup page.",
};

/** Words for the connection's last sync error; null when there is none. */
export function describeSyncError(code) {
  if (!code) return null;
  return SYNC_ERRORS[code] ?? "The last sync didn't finish. It will try again.";
}

const CODE_MESSAGES = {
  project_exists: "A project with that ID already exists — choose another.",
  initials_taken: "Someone on this project already uses those initials — try another set.",
  platform_project_locked: LOCKED_NOTE,
  integration_required: INTEGRATION_REMINDER,
  acc_disconnected: "The ACC connection has expired — reconnect, then try again.",
  connection_changed: "The ACC settings changed while this was being checked — reload the page and try again.",
  db_unavailable: "The database is unavailable right now.",
  auth_unavailable: "Sign-in can't be checked right now — please try again in a minute.",
  sync_running: "A sync is running — try again in a minute.",
};

/**
 * Change the project's status: the project PATCH the Details form used (audited server-side);
 * shared by the Project status section and the setup checklist's "Make project active".
 */
export function patchProjectStatus(api, status, { timeoutMs = 8000 } = {}) {
  return api.patch("", { status }, { timeoutMs });
}

/** User-facing text for a setup API failure; `fallback` for anything unrecognised. */
export function describeSetupError(err, fallback = "Something went wrong — please try again.") {
  const code = err?.body?.error;
  if (code && CODE_MESSAGES[code]) return CODE_MESSAGES[code];
  if (err instanceof AccDisconnectedError) return CODE_MESSAGES.acc_disconnected;
  if (err instanceof TimeoutError) return "The server is taking too long to answer.";
  if (err instanceof ForbiddenError) return "You don't have permission to do that.";
  if (err instanceof NotFoundError) return "This project is no longer available.";
  if (err?.status === 0) return "Can't reach the server.";
  if (err?.status === 503) return CODE_MESSAGES.db_unavailable;
  if (code === "acc_error") return "ACC didn't answer as expected — please try again.";
  return fallback;
}

/**
 * A failure worth retrying with the same input: offline, timed out, rate-limited, a server
 * error, or no HTTP answer at all (e.g. sign-in token trouble). Other 4xx answers (bad value,
 * conflict, no permission, gone) stand until the input changes.
 */
export function isTransientError(err) {
  if (err instanceof TimeoutError) return true;
  if (!(err instanceof ApiError)) return true;
  return err.status === 0 || err.status === 429 || err.status >= 500;
}

/**
 * The setup page's condition settings (Scope / Received by NYA / Tags): shown to people who
 * manage members, whatever mode GET /views reports (every project works on saved views; a
 * project still marked with the old increment setup gets the Views section's note instead of
 * hidden settings).
 */
export function showConditionSettings(canManageMembers) {
  return !!canManageMembers;
}
