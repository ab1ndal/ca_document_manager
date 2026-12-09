// Project setup helpers: client-side validation that mirrors the server's rules (the server
// still checks everything) and copy for the setup API's error codes. No raw ids or codes reach
// the UI.

import { AccDisconnectedError, ApiError, ForbiddenError, NotFoundError, TimeoutError } from "./api.js";
import { RFI, SUBMITTAL, kindUi } from "./itemKinds.js";
import { enabledKinds } from "./kindLocation.js";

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

/** The New project dialog's hint under "Project ID": this app's own name for links, not ACC's. */
export const PROJECT_ID_HINT =
  "This app's short name for the project, used in its links; filled in from the name. It isn't the ACC project (you pick that later). Lowercase letters, numbers and hyphens; it can't be changed later.";
/** The one "allow our app in ACC" note (Connection step) and the `integration_required` error. */
export const INTEGRATION_REMINDER =
  "Ask the project owner's ACC account admin to add our app under Account Admin → Custom Integrations. Until then ACC can't confirm the account for the ACC project.";
/** Platform project step: the connection sees no ACC account (usually the app isn't allowed yet). */
export const NO_HUBS_NOTE =
  "This connection can't see any ACC account. Check that the ACC account admin has added our app (see Connection).";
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

/** The project's document types as stored, in the app's order (none stored: RFIs); the one rule
 * is `enabledKinds` (lib/kindLocation.js), shared with the header switch and the landing kind. */
export const projectKinds = enabledKinds;

const nounOf = (kind) => kindUi(kind).nounPlural;
const lowerOf = (kind) => kindUi(kind).countMany;

export const DOCUMENT_TYPE_WORDS = {
  description: "What this project reads from ACC and lists. Each type can be turned off; at least one stays on.",
  checking: "Checking ACC access...",
  checkNow: "Check ACC access",
  checkAgain: "Check again",
  turningOff: "Turning off...",
  turningOn: "Turning on...",
  adminOnly: "Only an Admin can turn document types on or off.",
  lastOn: "At least one document type stays on.",
  on: (kind = SUBMITTAL) => `${nounOf(kind)} are on. The first read from ACC has started.`,
  onQueued: (kind = SUBMITTAL) => `${nounOf(kind)} are on. The first read from ACC starts as soon as the running sync ends.`,
  onPending: (kind = SUBMITTAL) =>
    `${nounOf(kind)} are on. ACC access is checked and the first read starts once ACC is connected and the ACC project is chosen.`,
  off: (kind = SUBMITTAL) => `${nounOf(kind)} are off. The ${lowerOf(kind)} already read stay stored.`,
  offState: "Off: the data already read is kept; nothing new is read.",
  notChecked: "On · ACC access not checked yet.",
  notSyncable: "On · ACC access is checked once ACC is connected and the ACC project is chosen.",
  checkedOk: (kind) => `On · the connected account can read ${lowerOf(kind)}.`,
  refusedState: "On · ACC refuses this account",
  turnOff: (kind) => `Turn off ${nounOf(kind)}`,
  confirmOffTitle: (kind) => `Turn off ${lowerOf(kind)}?`,
  confirmOffText: (kind) =>
    `The ${lowerOf(kind)} already read stay stored. The ${nounOf(kind)} page, its sync and its exports go away until an Admin turns them on again.`,
  presetMissing: "Submittals are on, but the starting view could not be created; open Edit views to add one.",
  companyUnknown:
    "Only submittals assigned to the connected person are matched; add NYA's company or role in setup.",
  reading: (source) =>
    `Reading submittals from ${source || "the source"}. The first read takes a few minutes; the list fills in as it goes.`,
  ready: "Submittals are read. The RFIs / Submittals switch shows in the header.",
};

// Refusals of the read check and other answers of PUT /item-kinds and POST /item-kinds/check,
// in words (never a code).
const ITEM_KINDS_CODES = {
  rfis_unavailable: "This ACC project doesn't offer RFIs to this app.",
  rfis_forbidden: "The connected ACC account can't read RFIs.",
  rfis_check_failed: "ACC didn't answer the RFIs check. Try again in a minute.",
  submittals_unavailable: "This ACC project doesn't support submittals (BIM 360 projects don't).",
  submittals_forbidden: "The connected ACC account can't read submittals.",
  submittals_check_failed: "ACC didn't answer the submittals check. Try again in a minute.",
  not_syncable: "Connect ACC and pick the ACC project first, then try again.",
  no_kind_on: "At least one document type stays on.",
  kinds_changed: "Someone else changed the document types. The page has been refreshed; try again.",
};

// A kept check answer's refusal, said under its type (the code itself is never shown).
const CHECK_REFUSALS = {
  rfis_unavailable: ITEM_KINDS_CODES.rfis_unavailable,
  submittals_unavailable: ITEM_KINDS_CODES.submittals_unavailable,
};

/** A refused read check (`{ok: false, code}`) of `kind` in words. */
export function checkRefusalText(kind, code) {
  return CHECK_REFUSALS[code] || `ACC doesn't allow the connected account to read ${lowerOf(kind)} on this project.`;
}

/** A 409 `kinds_changed` of PUT /item-kinds: someone else changed the types (re-read the project). */
export const isKindsChanged = (err) => err?.body?.error === "kinds_changed";

/**
 * Whether turning a type on runs the server's ACC read check first: only when the project can
 * sync (setup / active, ACC connected with a confirmed account, an ACC project picked); else the
 * type is turned on and checked later.
 */
export function canCheckAcc(project) {
  if (!project || !["setup", "active"].includes(project.status)) return false;
  const conn = project.connection || {};
  return !!conn.connected && !!(conn.accountName || conn.accountEmail) && !!project.platformProject;
}

/** A failed document-type switch in words. */
export function describeItemKindsError(err) {
  const code = err?.body?.error;
  if (code && ITEM_KINDS_CODES[code]) return ITEM_KINDS_CODES[code];
  return describeSetupError(err, "Couldn't change the document types. Try again.");
}

/** A "Check ACC access" with no answer to keep (not syncable, ACC down) in words. */
export function describeItemKindCheckError(err) {
  if (err?.body?.error === "not_syncable") return "Connect ACC and pick the ACC project first, then check again.";
  return describeSetupError(err, "Couldn't check ACC access. Try again.");
}

/** POST /item-kinds/check for one kind (Admins). */
export const checkItemKind = (api, kind) =>
  api.post(`/item-kinds/check?kind=${encodeURIComponent(kind)}`, undefined, { timeoutMs: ITEM_KINDS_TIMEOUT_MS });

/**
 * The ACC read check of every kind in `kinds` (after the ACC project is picked): per kind its
 * answer, or null when it could not run (not syncable yet, ACC down). Never rejects.
 */
export function runItemKindChecks(api, kinds) {
  return Promise.all(kinds.map((k) => checkItemKind(api, k).then((out) => out || null, () => null)));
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
const revisionRows = (n) => `${Number(n ?? 0).toLocaleString("en-US")} ${Number(n) === 1 ? "submittal revision" : "submittal revisions"}`;

// The table lists one row per revision, so the counts are the revision rows' when the server
// sends them (`revisionsMarked` / `revisionsUnmarked`), else the submittals' (older answers).
const markCounts = (out) =>
  Number.isFinite(out?.revisionsMarked)
    ? { marked: revisionRows(out.revisionsMarked), unmarked: Number(out.revisionsUnmarked ?? 0) }
    : { marked: submittals(out?.marked ?? 0), unmarked: Number(out?.unmarked ?? 0) };

/** The confirmation before a save: what the preview counted. */
export const nyaPartiesConfirmText = (out = {}) => {
  const c = markCounts(out || {});
  return `This marks ${c.marked} as NYA's (${c.unmarked.toLocaleString("en-US")} unmarked). Save?`;
};

/** After a save: what it changed. */
export const nyaPartiesSavedText = (out = {}) => {
  const c = markCounts(out || {});
  return `Saved. ${c.marked} newly marked as NYA's, ${c.unmarked.toLocaleString("en-US")} unmarked.`;
};

/** A failed NYA-parties preview or save in words; `saving` = a save (a timeout may have saved). */
export function describeNyaPartiesError(err, { saving = false } = {}) {
  const code = err?.body?.error;
  if (code === "sync_running") return NYA_PARTIES_WORDS.syncRunning;
  if (code === "stale_options") return NYA_PARTIES_WORDS.staleOptions;
  if (code === "stale_settings") return NYA_PARTIES_WORDS.staleSettings;
  if (err instanceof TimeoutError) return saving ? NYA_PARTIES_WORDS.timeout : NYA_PARTIES_WORDS.previewTimeout;
  return describeSetupError(err, saving ? "Couldn't save NYA's company or role. Try again." : "Couldn't count what this changes. Try again.");
}

// The NYA review time (PM, Admin; per document type): the contract's business days after
// "Received by NYA" for the "NYA due (calculated)" date. Computed when rows are read, so a save
// rewrites nothing. Saved in business days only (the contract's unit).
const dayWords = (n, unit) =>
  `${n} ${unit === "calendar" ? "calendar" : "business"} ${Number(n) === 1 ? "day" : "days"}`;

export const REVIEW_TIME_WORDS = {
  title: "NYA review time",
  description: (kind = SUBMITTAL) =>
    `The contract's review time for ${lowerOf(kind)}: when NYA's response is due after Received by NYA.`,
  label: (kind = SUBMITTAL) => `NYA review time for ${lowerOf(kind)}`,
  suffix: "business days (Mon-Fri)",
  help: "Due date = Received by NYA + this many business days. Holidays are not skipped.",
  notSet: (days, unit) =>
    days
      ? `Not set yet: using ${dayWords(days, unit)} until you save the contract's review time.`
      : "Not set yet: enter the contract's review time.",
  invalid: "Enter a whole number of business days from 1 to 90.",
  save: "Save review time",
  loadFailed: "Couldn't load the NYA review time.",
  saveFailed: "Couldn't save the NYA review time. Try again.",
};

// "Overdue by" (PM, Admin; one per project): which of the two due dates the dashboard and the
// "Engr" tally count "overdue" against. Unset = Due (ACC) (existing projects keep today's
// numbers); new projects start on NYA due (calculated).
export const OVERDUE_BY_PATH = "/settings/overdue-by";
export const OVERDUE_BY_WORDS = {
  title: "Overdue by",
  description: "Which due date the dashboard and the Engr counts use for overdue and due soon.",
  label: "Count overdue by",
  options: [
    { value: "review_time", label: "NYA due (calculated)", hint: "Received by NYA + the NYA review time" },
    { value: "acc", label: "Due (ACC)", hint: "The due date in ACC" },
  ],
  saved: (value) => `Overdue now counts by ${value === "acc" ? "Due (ACC)" : "NYA due (calculated)"} for everyone on this project.`,
  loadFailed: "Couldn't load the overdue setting.",
  saveFailed: "Couldn't save the overdue setting. Try again.",
};

/** The table / export name of the due date "overdue" counts against (`overdueBy` of an answer). */
/** "Overdue by" is offered only while RFIs are on: the dashboard and the Engr counts are RFI-only. */
export const overdueByOffered = (kinds) => Array.isArray(kinds) && kinds.includes(RFI);

export const overdueDateName = (value) => (value === "review_time" ? "NYA due (calculated)" : "Due (ACC)");

/**
 * A review-days answer as {days, unit, saved}; an older answer with only
 * `reviewBusinessDays` (submittals) counts as saved business days. null when unusable.
 */
export function normalizeReviewTime(res) {
  if (Number.isInteger(res?.days) && res.days > 0) {
    return { days: res.days, unit: res.unit === "calendar" ? "calendar" : "business", saved: res.saved === true };
  }
  if (Number.isInteger(res?.reviewBusinessDays)) return { days: res.reviewBusinessDays, unit: "business", saved: true };
  return null;
}

/** After a save: the new time and who it reaches. */
export const reviewTimeSavedText = (n, kind = SUBMITTAL) =>
  `NYA review time for ${lowerOf(kind)} saved: ${dayWords(n, "business")}. Everyone on this project sees the new due dates.`;

/** A failed review-time save in words (never the code). */
export function describeReviewTimeError(err) {
  if (err?.body?.error === "bad_review_days") return REVIEW_TIME_WORDS.invalid;
  return describeSetupError(err, REVIEW_TIME_WORDS.saveFailed);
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

/**
 * Whether the project's status of a member / person is active: `projectStatus` (GET /members),
 * else a directory person's `status`; the old members list (neither) counts as active.
 */
const activeOnProject = (m) => (m?.projectStatus ?? (m?.kind ? m.status : null) ?? "active") === "active";

/**
 * Whether `email` is the project's only active PM (marking them inactive or demoting them leaves
 * no PM). Inactive PMs (on the project, at NYA, left NYA) never count.
 */
export function isLastPm(members, email) {
  const pms = (members || []).filter((m) => m.role === "pm" && activeOnProject(m));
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
  source_not_available: "That source can't be set up yet. Pick Autodesk Construction Cloud (ACC).",
  initials_taken: "Someone on this project already uses those initials — try another set.",
  // people (project directory, the NYA list)
  person_inactive: "That person was marked inactive. Pick someone else, or make them active again first.",
  person_firm_inactive: "That person is inactive at NYA. An Admin can change that on the NYA list.",
  person_former: "That person left NYA, so they can't be added to a project.",
  person_left_out: "That person is marked as not NYA staff on the NYA list. An Admin can bring them back to review.",
  person_exists: "That person is already on this project.",
  cannot_mark_self: "You can't mark yourself inactive.",
  directory_full: "This project already lists 2,000 people. Mark people inactive or ask an Admin.",
  not_in_firm_list: "They're not in the NYA list yet. Ask an Admin to add them to the NYA list.",
  staff_fields_on_firm_list: "NYA staff names and emails come from the NYA list. Ask an Admin to change them there.",
  member_not_addressable: "This person's email now belongs to someone else. Change them in the project's People list.",
  stale_person: "Someone changed these people meanwhile; check and try again.",
  initials_required: "Enter initials: the name has no letters to make them from.",
  bad_initials: "Use letters A to Z only.",
  firm_person_required: "Pick someone from the NYA list.",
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

// ------------------------------------------------------------------ people (project directory)

/** The People list's filters: Active (default) · Inactive & former · All. */
export const PEOPLE_FILTERS = [
  { value: "active", label: "Active" },
  { value: "inactive", label: "Inactive & former" },
  { value: "all", label: "All" },
];

/** A search box above the list only when it holds more than this many people. */
export const PEOPLE_SEARCH_FROM = 20;

const isActive = (p) => (p?.status || "active") === "active";
const inFilter = (p, filter) => (filter === "all" ? true : filter === "inactive" ? !isActive(p) : isActive(p));

/** {active, inactive, all}: how many people each filter shows. */
export function peopleFilterCounts(people) {
  const list = people || [];
  const active = list.filter(isActive).length;
  return { active, inactive: list.length - active, all: list.length };
}

/**
 * The people one filter shows, in list order; `query` (already folded) matched against
 * `searchKeyOf(p)` (lib/people.js `searchKey`: name, initials, company).
 */
export function filterPeople(people, filter, query, searchKeyOf) {
  const q = String(query ?? "").trim();
  return (people || []).filter((p) => inFilter(p, filter) && (!q || searchKeyOf(p).includes(q)));
}

/** The quiet tag of a row: "NYA · PM", "NYA · Staff", "Outside · Arup", "Outside", "Company". */
export function personTag(p) {
  if (p?.kind === "staff" || p?.kind === "member") return `NYA · ${p.role === "pm" ? "PM" : "Staff"}`;
  if (p?.kind === "outside_person") return p.company ? `Outside · ${p.company}` : "Outside";
  if (p?.kind === "company") return "Company";
  return "";
}

const STATUS_WORDS = {
  inactive: "Inactive on this project",
  firm_inactive: "Inactive at NYA",
  former: "Left NYA",
};

/** The status words of a row that is not active (managers see the three kinds apart); null when active. */
export const personStatusWords = (p) => STATUS_WORDS[p?.status] ?? null;

/** The name a sentence uses for a person: their name, else "This person" (never an email or id). */
export const personName = (p) => String(p?.name ?? "").trim() || "This person";

/** The confirm text of "Mark inactive on this project". */
export function markInactiveText(p) {
  const initials = p?.initials ? ` Initials ${p.initials} stay reserved for them.` : "";
  return (
    `${personName(p)} loses access to this project now. Their name and initials stay on every RFI ` +
    `they're assigned to.${initials} You can make them active again any time.`
  );
}

/** The toast after marking someone inactive: where they are now and the lasting way back (U11, U19). */
export const markedInactiveToast = (p) =>
  `${personName(p)} marked inactive. Make them active again any time under Inactive & former.`;

/**
 * The words of a refused people write: `initials_taken` names who holds them ("Reserved for
 * Eric Snow (ES)."), a refusal that names a person says who; else the setup words.
 */
export function describePeopleError(err, fallback = "Couldn't save that change — please try again.") {
  const body = err?.body || {};
  if (body.error === "initials_taken") {
    return body.holder ? `Reserved for ${body.holder}. Initials stay with one person for good.` : CODE_MESSAGES.initials_taken;
  }
  if (body.error === "person_exists" && body.person?.label) return `${body.person.label} is already on this project.`;
  if (body.error === "person_inactive" && body.person?.label) {
    return `${body.person.label} was marked inactive. Pick someone else, or ask a PM.`;
  }
  return describeSetupError(err, fallback);
}

/** null when `value` fits a company's initials (1-8 letters A-Z), else what to fix. */
export function validateCompanyInitials(value) {
  const v = normalizeInitials(value);
  if (!v) return "Enter initials.";
  if (!/^[A-Z]{1,8}$/.test(v)) return "Use 1 to 8 letters, A to Z.";
  return null;
}

/** "8 NYA staff, 2 new in the NYA list" (the staff search's polite status line). */
export function candidatesStatus(kept, fresh, truncated = false) {
  const parts = [`${kept} NYA staff`];
  if (fresh) parts.push(`${fresh} new in the NYA list`);
  return parts.join(", ") + (truncated ? ". Type more to narrow the list." : ".");
}

/** The kinds "Add people" offers. */
export const ADD_PEOPLE_KINDS = [
  { value: "staff", label: "NYA staff", hint: "From the NYA list" },
  { value: "outside_person", label: "Outside person", hint: "Consultant, contractor, client" },
  { value: "company", label: "Company or group", hint: "Assigned as a whole" },
];
export const NOT_IN_LIST = "Not in the list? Ask an Admin to add them to the NYA list.";
export const KEPT_GROUP = "NYA staff";
export const NEW_GROUP = "New in the NYA list (not reviewed yet)";
export const NEW_GROUP_NOTE = "Not reviewed yet. An Admin confirms new people.";

/** Candidates (GET /people/candidates) as picker items: reviewed staff first, then new people. */
export function candidateItems(res) {
  const kept = (res?.kept || []).map((c) => ({ ...c, key: c.firmPersonId, group: KEPT_GROUP }));
  const fresh = (res?.new || []).map((c) => ({ ...c, key: c.firmPersonId, group: NEW_GROUP, unreviewed: true }));
  return [...kept, ...fresh];
}
