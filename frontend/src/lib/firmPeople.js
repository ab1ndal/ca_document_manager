// Words and pure rules of the Admin portal's "People" tab: the NYA list (people-directory Task 8b).
// Server shapes: GET /api/firm/people -> {people: [firm_view], refresh, source, domains};
// firm_view = {id, name, nameOverride, displayName, upn, email, jobTitle, department, initials,
// reviewState new|kept|excluded, firmStatus active|inactive|left, source, entraState
// enabled|disabled|missing|unknown, entraSeenAt, linked, linkCheck, suggestion {code} | null,
// projects [{projectId, name, role, projectStatus}], version}. Ids are keys only: never shown.
import { fold } from "./people.js";
import { formatDateTime } from "./dates.js";

const TZ = "America/Los_Angeles";

// ------------------------------------------------------------------ filters

/** The segmented filter, in order (U15: "Not NYA staff" is the prune state, API `excluded`). */
export const FIRM_FILTERS = [
  { value: "review", label: "To review" },
  { value: "staff", label: "NYA staff" },
  { value: "left", label: "Left NYA" },
  { value: "excluded", label: "Not NYA staff" },
  { value: "all", label: "All" },
];
const FILTER_VALUES = new Set(FIRM_FILTERS.map((f) => f.value));
export const isFirmFilter = (v) => FILTER_VALUES.has(v);

const IN_FILTER = {
  review: (p) => p.reviewState === "new",
  staff: (p) => p.reviewState === "kept", // kept, any NYA status
  left: (p) => p.firmStatus === "left",
  excluded: (p) => p.reviewState === "excluded",
  all: () => true,
};

/** Secondary chips (any number on; a person must match every chip that is on). */
export const FIRM_CHIPS = [
  { value: "linkCheck", label: "Check: same person?" },
  { value: "disabled", label: "Entra account disabled" },
  { value: "missing", label: "Not in Entra any more" },
  { value: "initials", label: "Initials needed" },
  { value: "duplicates", label: "Possible duplicates" },
];

/** Folded names held by more than one person ("Possible duplicates"). */
export function duplicateNames(people) {
  const seen = new Map();
  for (const p of people || []) {
    const k = fold(p.name);
    if (k) seen.set(k, (seen.get(k) || 0) + 1);
  }
  return new Set([...seen].filter(([, n]) => n > 1).map(([k]) => k));
}

function chipTest(chip, dupes) {
  switch (chip) {
    case "linkCheck": return (p) => !!p.linkCheck;
    case "disabled": return (p) => p.entraState === "disabled";
    case "missing": return (p) => p.entraState === "missing";
    case "initials": return (p) => p.reviewState === "kept" && p.firmStatus !== "left" && !p.initials;
    case "duplicates": return (p) => dupes.has(fold(p.name));
    default: return () => true;
  }
}

/** What the search box matches: name, initials, email, sign-in name, job title, department. */
export const firmSearchKey = (p) =>
  [p.name, p.initials, p.email, p.upn, p.jobTitle, p.department].map(fold).join(" ");

/** `{review, staff, left, excluded, all}` counts, and each chip's count over everyone. */
export function firmCounts(people) {
  const list = people || [];
  const dupes = duplicateNames(list);
  const counts = Object.fromEntries(FIRM_FILTERS.map((f) => [f.value, list.filter(IN_FILTER[f.value]).length]));
  const chips = Object.fromEntries(FIRM_CHIPS.map((c) => [c.value, list.filter(chipTest(c.value, dupes)).length]));
  return { ...counts, chips };
}

/** The rows one filter + chips + query show (list order kept). */
export function filterFirmPeople(people, { filter = "all", chips = [], query = "" } = {}) {
  const list = people || [];
  const dupes = duplicateNames(list);
  const tests = [IN_FILTER[filter] ?? IN_FILTER.all, ...chips.map((c) => chipTest(c, dupes))];
  const q = fold(query);
  return list.filter((p) => tests.every((t) => t(p)) && (!q || firmSearchKey(p).includes(q)));
}

// ------------------------------------------------------------------ row words

export const FIRM_STATUS_WORDS = { active: "Active", inactive: "Inactive at NYA", left: "Left NYA" };
export const firmStatusText = (s) => FIRM_STATUS_WORDS[s] ?? "Active";

/** The Entra column: only when something is off (status never by colour alone). */
export function entraText(p) {
  if (p.entraState === "disabled") return "Account disabled";
  if (p.entraState === "missing") return "Not in Entra any more";
  if (!p.linked && (p.source === "manual" || p.source === "member")) return "Not from Entra";
  return "";
}

/** The review suggestion as a quiet reason ("Email outside nyase.com"); "" for none. */
export function suggestionText(p, domains = []) {
  switch (p?.suggestion?.code) {
    case "no_person_name": return "No first or last name";
    case "disabled": return "Account disabled";
    case "outside_domains": {
      const list = (domains || []).filter(Boolean);
      return list.length ? `Email outside ${list.join(", ")}` : "Email outside the NYA domains";
    }
    default: return "";
  }
}

/** "On 2 projects" / "" (the sheet lists names and roles). */
export const projectCountText = (p) => {
  const n = p?.projects?.length || 0;
  return n ? `On ${n} ${n === 1 ? "project" : "projects"}` : "";
};

const ROLE = { pm: "PM", staff: "Staff" };
const PROJECT_STATUS = { active: "", inactive: "inactive on this project", firm_inactive: "inactive at NYA", former: "left NYA" };
/** "UCSF · PM" / "UCSF · Staff, inactive on this project". */
export function projectLine(pr) {
  const role = ROLE[pr.role] ?? "Staff";
  const st = PROJECT_STATUS[pr.projectStatus] ?? "";
  return `${pr.name || "Untitled project"} · ${role}${st ? `, ${st}` : ""}`;
}

// ------------------------------------------------------------------ bulk

/** Rows a bulk action applies to: Keep = not kept yet; Not NYA staff = not on any project, not excluded yet. */
export const canKeep = (p) => p.reviewState !== "kept";
export const canExclude = (p) => p.reviewState !== "excluded" && !(p.projects?.length);
export const canBringBack = (p) => p.reviewState === "excluded";

/** The review call's changes for `people` going to `state` (only those it changes). */
export function reviewChanges(people, state) {
  const eligible = { kept: canKeep, excluded: canExclude, new: canBringBack }[state] ?? (() => false);
  return (people || []).filter(eligible).map((p) => ({ id: p.id, state, version: p.version }));
}

/** "2 selected people are on projects and can't be marked: Eleanor Siow, Ana Zhou." (U10) */
export function onProjectsNote(selected) {
  const blocked = (selected || []).filter((p) => p.reviewState !== "excluded" && p.projects?.length);
  if (!blocked.length) return "";
  const names = blocked.map((p) => p.name || "Unnamed person").join(", ");
  return blocked.length === 1
    ? `1 selected person is on projects and can't be marked: ${names}.`
    : `${blocked.length} selected people are on projects and can't be marked: ${names}.`;
}

/** "3 selected" (the bulk bar's polite live text). */
export const selectedText = (n) => (n ? `${n} selected` : "");

/** The toast after a bulk review, with the lasting way back (U19). */
export function reviewedToast(state, n) {
  const who = n === 1 ? "1 person" : `${n} people`;
  if (state === "kept") return `${who} kept in the NYA list. PMs can add them to projects now.`;
  if (state === "excluded") return `${who} marked not NYA staff. Bring them back any time under Not NYA staff.`;
  return `${who} moved back to review.`;
}

// ------------------------------------------------------------------ header lines

const timeFmt = new Intl.DateTimeFormat("en-US", { timeZone: TZ, hour: "numeric", minute: "2-digit" });
const dayFmt = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" });

/** "today 5:02 AM" / "yesterday 5:02 AM" / "12/03/2026 5:02 AM PT" (Pacific). */
export function whenText(iso, now = new Date()) {
  const d = iso ? new Date(iso) : null;
  if (!d || Number.isNaN(d.getTime())) return "";
  const day = dayFmt.format(d);
  const time = timeFmt.format(d).replace(/\u202f/g, " ");
  if (day === dayFmt.format(now)) return `today ${time}`;
  if (day === dayFmt.format(new Date(now.getTime() - 86400000))) return `yesterday ${time}`;
  return formatDateTime(iso);
}

export const ENTRA_OFF_TEXT =
  "Microsoft Entra isn't connected. Upload the users file from the Entra admin center, or add people by hand.";

/** The source line under the header (without its "Refresh now" button). */
export function sourceText(source, refresh, now = new Date()) {
  if (source !== "graph") return ENTRA_OFF_TEXT;
  const when = whenText(refresh?.lastSuccessAt, now);
  return when ? `From Microsoft Entra · refreshed ${when}` : "From Microsoft Entra · not refreshed yet";
}

const STALE_MS = 36 * 3600 * 1000;
/** Graph on and no good refresh for 36 h (the server's `firmDirectory.stale` rule). */
export function isStale(source, refresh, now = new Date()) {
  if (source !== "graph") return false;
  const t = refresh?.lastSuccessAt ? Date.parse(refresh.lastSuccessAt) : NaN;
  return Number.isNaN(t) || now.getTime() - t > STALE_MS;
}

const GRAPH_BANNERS = {
  graph_forbidden:
    "The app can't read Microsoft Entra yet. IT needs to grant it the User.Read.All permission; if they granted it recently, it can take up to a day to work. Until then, upload the users file.",
  graph_unauthorized:
    "The app can't read Microsoft Entra yet. IT needs to grant it the User.Read.All permission; if they granted it recently, it can take up to a day to work. Until then, upload the users file.",
  graph_no_credential: "The app's Azure identity isn't set up to read Microsoft Entra. Until it is, upload the users file.",
};
const NO_ANSWER = new Set(["graph_throttled", "graph_unreachable", "graph_failed", "graph_timeout", "graph_bad_next_link", "graph_too_many_pages", "refresh_failed"]);

/**
 * The banner for the last refresh, or null: `{tone: "error"|"warning"|"note", text, filter?}`.
 * An error names what to do; a `warning` run is a quieter note with the count to check.
 */
export function refreshBanner(source, refresh, now = new Date()) {
  if (!refresh) return null;
  if (refresh.lastStatus === "error" && refresh.lastError) {
    const code = refresh.lastError;
    if (GRAPH_BANNERS[code]) return { tone: "error", text: GRAPH_BANNERS[code] };
    const asOf = whenText(refresh.lastSuccessAt, now);
    const head = code === "graph_timeout" ? "Microsoft Entra didn't answer in time." : "Microsoft Entra didn't answer.";
    if (NO_ANSWER.has(code) || code.startsWith("graph_")) {
      const list = asOf ? ` The list is as of ${asOf}.` : "";
      const again = source === "graph" ? " The app tries again within an hour." : "";
      return { tone: "error", text: `${head}${list}${again}` };
    }
    return { tone: "error", text: "The last refresh of the NYA list didn't finish. Nothing was changed." };
  }
  if (isStale(source, refresh, now)) {
    const since = whenText(refresh.lastSuccessAt, now);
    return {
      tone: "warning",
      text: since
        ? `The NYA list hasn't been refreshed from Microsoft Entra since ${since}.`
        : "The NYA list hasn't been refreshed from Microsoft Entra yet.",
    };
  }
  if (refresh.lastStatus === "warning") {
    const c = refresh.lastCounts || {};
    const check = Number(c.linkCandidates || 0) + Number(c.ambiguous || 0);
    if (check > 0) {
      return {
        tone: "note",
        text: `The last refresh found ${check === 1 ? "1 person" : `${check} people`} to check: an email that may belong to someone else.`,
        filter: "linkCheck",
      };
    }
    if (refresh.lastError === "lease_lost") return { tone: "note", text: "The last refresh stopped early and changed nothing. The next one picks up." };
    return { tone: "note", text: "The last refresh left some people unchanged to be safe. Check the people flagged below." };
  }
  return null;
}

/** "14 people are new in the NYA list. Review them so PMs can add them to projects." */
export function reviewBannerText(n) {
  if (!n) return "";
  return `${n === 1 ? "1 person is" : `${n} people are`} new in the NYA list. Review them so PMs can add them to projects.`;
}

/** The refresh button's polite status lines (U16). */
export const REFRESH_RUNNING = "Reading Microsoft Entra…";
export const REFRESH_SLOW = "Still refreshing. The list updates when it finishes; check back in a few minutes.";

// ------------------------------------------------------------------ sheet

/** The Left NYA confirm: the projects they lose and what that means (S8 wording, R3.1). */
export function leftConfirmText(p, { envRole = "" } = {}) {
  const projects = (p.projects || []).filter((pr) => pr.projectStatus === "active" || !pr.projectStatus);
  const lines = [];
  lines.push(
    projects.length
      ? `${p.name || "They"} will lose ${projects.length === 1 ? "1 project" : `${projects.length} projects`}: ${projects.map((pr) => pr.name || "Untitled project").join(", ")}.`
      : `${p.name || "They"} is on no project now.`
  );
  lines.push("They can't sign in to any project. History keeps their name.");
  if (!p.linked) {
    lines.push("They never signed in. If their email is reused, the new person can sign in after the next Microsoft Entra refresh lists them as a new person, or after an Admin answers Same person / New person.");
  }
  if (envRole) lines.push(`Also remove them from ${envRole} in the app settings.`);
  return lines;
}

export const STATUS_HELP = {
  active: "Can be added to projects and sign in to the projects they're on.",
  inactive: "On leave or away: PMs can't add them, and they can't sign in to projects. Their assignments stay.",
  left: "Left the company: they can't sign in anywhere. History keeps their name and initials.",
};

/** "ES stays reserved for Eleanor; ESI becomes her initials on every project without project-only initials." */
export function initialsConfirmText(p, next) {
  const first = (p.name || "").split(/\s+/)[0] || "them";
  const old = p.initials;
  const head = old ? `${old} stays reserved for ${first}; ` : "";
  return `${head}${next} becomes ${first}'s initials on every project without project-only initials.`;
}

// ------------------------------------------------------------------ errors

const FIRM_ERRORS = {
  stale_person: "Someone changed these people meanwhile; check and try again.",
  cannot_mark_self: "You can't change your own status.",
  last_admin: "Another Admin must stay active.",
  person_exists: "That person is already in the NYA list.",
  refresh_running: "A refresh is running. The list updates when it finishes.",
  graph_off: ENTRA_OFF_TEXT,
  no_link_candidate: "There's nothing to check for this person any more. The list was reloaded.",
  person_left: "This person is marked as left NYA. Set them to active first, then link the account.",
  oid_in_use: "That Microsoft account already belongs to another person in the NYA list.",
  bad_request: "That value isn't valid. Check it and try again.",
  not_csv: "That isn't a CSV file. Download the users file from Microsoft Entra and choose it here.",
  too_large: "The file is larger than 5 MB. Download only the users list from Microsoft Entra.",
  bad_encoding: "The file isn't readable text. Download it again from Microsoft Entra: Users > All users > Download users.",
  missing_columns:
    "The file has no Object ID column. In Microsoft Entra: Users > All users, add the Object ID, Account enabled, Job title and Department columns (Manage view > Edit columns), then Download users.",
  invalid_email: "Enter a full email address.",
  bad_initials: "Use 1 to 4 letters or digits.",
  initials_required: "Enter initials: the name has no letters to make them from.",
};

/** Words for a refused NYA-list call; `people` (the loaded list) lets `person_on_projects` name projects. */
export function describeFirmError(err, fallback = "Couldn't save that change. Please try again.", people = []) {
  const body = err?.body || {};
  const code = body.error;
  if (code === "initials_taken") {
    const where = body.project ? ` on ${body.project}` : "";
    return body.holder ? `Those initials are used by ${body.holder}${where}. Initials stay with one person for good.` : "Those initials are taken. Initials stay with one person for good.";
  }
  if (code === "person_on_projects") {
    const label = body.person?.label || "";
    // the refusal names the person by label ("Name (INI)"): find their row to list projects
    const row = (people || []).find((p) => p.name && (label === p.name || label.startsWith(`${p.name} (`)));
    const names = (row?.projects || []).map((pr) => pr.name).filter(Boolean);
    const who = row?.name || label || "This person";
    return names.length
      ? `${who} is on ${names.length === 1 ? "1 project" : `${names.length} projects`} (${names.join(", ")}). Mark them inactive there instead of marking them not NYA staff.`
      : `${who} is on a project. Mark them inactive there instead of marking them not NYA staff.`;
  }
  if (code === "person_exists" && body.person?.label) return `${body.person.label} is already in the NYA list.`;
  if (FIRM_ERRORS[code]) return FIRM_ERRORS[code];
  if (err?.status === 403) return "Only Admins can change the NYA list.";
  if (err?.status === 404) return "The NYA list is being updated. Reload in a minute.";
  if (err?.status === 0) return "Can't reach the server. Check the connection and try again.";
  return fallback;
}

// ------------------------------------------------------------------ CSV import

const n = (v) => Number(v || 0);
const plural = (k, one, many) => (k === 1 ? `1 ${one}` : `${k} ${many}`);

/** The preview's sentences: totals, ignored columns, skipped lines and warnings (no names, no ids). */
export function csvPreviewLines(preview) {
  if (!preview) return [];
  const c = preview.counts || {};
  const lines = [];
  const parts = [];
  if (n(c.adds)) parts.push(`${n(c.adds)} new`);
  if (n(c.updates)) parts.push(`${n(c.updates)} with changed details`);
  if (n(c.disabled)) parts.push(`${n(c.disabled)} now disabled`);
  if (n(c.enabled)) parts.push(`${n(c.enabled)} enabled again`);
  if (n(c.back)) parts.push(`${n(c.back)} back in Entra`);
  const head = preview.users != null ? `${plural(n(preview.users), "person", "people")} in the file.` : "";
  lines.push(`${head}${head ? " " : ""}${parts.length ? `${parts.join(", ")}.` : "Nothing new to import."}`);
  const ignored = preview.ignoredColumns?.length || 0;
  if (ignored) lines.push(`${plural(ignored, "other column was", "other columns were")} ignored (phone, address and the like are never read).`);
  const skipped = c.skipped || {};
  if (n(skipped.matches_unlinked_row)) {
    lines.push(`${plural(n(skipped.matches_unlinked_row), "person in the file matches someone", "people in the file match people")} already in the list who haven't signed in yet. They're linked when they sign in or at the next Entra refresh.`);
  }
  const bad = (preview.skippedLines || []).length;
  if (bad) lines.push(`${plural(bad, "line was", "lines were")} skipped (no object id or no sign-in name).`);
  for (const w of preview.warnings || []) {
    if (w === "no_account_enabled") lines.push("This file has no Account enabled column, so disabled accounts can't be flagged.");
    else if (w === "upn_reused") lines.push("Some people use the email of an earlier entry (Left NYA or Not NYA staff). They're added for review; the earlier entry is kept apart.");
    else if (w === "upn_reused_candidate" || w === "ambiguous_link") lines.push("Some emails may belong to someone else. They show under Check: same person? after the import.");
  }
  return lines;
}

/** "The list changed since you checked the file: 2 new instead of 3." ("" when the same). */
export function csvChangedText(checked, applied) {
  const a = n(checked?.counts?.adds);
  const b = n(applied?.counts?.adds);
  if (!checked || !applied || a === b) return "";
  return `The list changed since you checked the file: ${b} new instead of ${a}.`;
}

/** The toast after an import. */
export function csvImportedText(applied) {
  const adds = n(applied?.adds);
  const updates = n(applied?.updates) + n(applied?.disabled) + n(applied?.enabled) + n(applied?.back);
  if (!adds && !updates) return "Imported the users file. Nothing changed.";
  const parts = [];
  if (adds) parts.push(`${adds} new ${adds === 1 ? "person" : "people"} to review`);
  if (updates) parts.push(`${updates} updated`);
  return `Imported the users file: ${parts.join(", ")}.`;
}

/** The env firm role a person holds by email ("FIRM_ADMINS" | "FIRM_PRINCIPALS" | ""), from the settings lists. */
export function envRoleOf(p, { admins = [], principals = [] } = {}) {
  const keys = [p?.upn, p?.email].filter(Boolean).map((e) => e.toLowerCase());
  if (keys.some((k) => admins.map((a) => a.toLowerCase()).includes(k))) return "FIRM_ADMINS";
  if (keys.some((k) => principals.map((a) => a.toLowerCase()).includes(k))) return "FIRM_PRINCIPALS";
  return "";
}
