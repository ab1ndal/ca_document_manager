// Human-readable labels for raw API values (ACC status enums, classifier sources, user IDs,
// user lists, locations).
// Shared by the table, the review panel and the Excel export so the same value reads the same
// everywhere. Unknown values fall back to a readable form instead of disappearing.

const STATUS = {
  draft: "Draft",
  submitted: "Submitted",
  open: "Open",
  openrev1: "Open (Rev. 1)",
  openrev2: "Open (Rev. 2)",
  answered: "Answered",
  answeredmanager: "Answered (Manager)",
  answeredrev1: "Answered (Rev. 1)",
  answeredrev2: "Answered (Rev. 2)",
  rejected: "Rejected",
  closed: "Closed",
  void: "Void",
};

/** "camelCase2" -> "Camel case 2" (fallback for enum values we have no label for). */
export function humanize(value) {
  const words = String(value)
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z0-9])/g, "$1 $2")
    .trim()
    .toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : "";
}

// not an ACC status: an earlier review round row of a reopened RFI (backend
// rfi_rounds.EARLIER_STATUS); kept outside STATUS, which mirrors ACC's options exactly
const ROUND_STATUS = { earlierround: "Earlier round" };

/** ACC RFI / response status: "openRev1" -> "Open (Rev. 1)". */
export function statusLabel(value) {
  if (value === null || value === undefined || value === "") return "";
  const key = String(value).toLowerCase();
  return STATUS[key] ?? ROUND_STATUS[key] ?? humanize(value);
}

// Classifier evidence sources (backend/classify.py SOURCES).
const SOURCES = {
  type: "RFI type",
  dropdown: "Label field",
  title: "Title",
  question: "Question",
};

const sourceLabel = (s) => SOURCES[s] ?? humanize(s);

/** "type, title~INC3x" -> "RFI type, Title (near match: INC3x)". */
export function matchedByLabel(value) {
  if (!value) return "";
  return String(value)
    .split(",")
    .map((part) => part.trim())
    .filter(Boolean)
    .map((part) => {
      const [source, raw] = part.split("~");
      return raw ? `${sourceLabel(source)} (near match: ${raw})` : sourceLabel(source);
    })
    .join(", ");
}

/**
 * Classifier reason, "; "-separated segments such as "dropdown = INC 3; title disagrees".
 * Only the leading source word of each segment is renamed, so RFI text inside a value is
 * never touched: "Label field: INC 3; Title disagrees".
 */
export function reasonLabel(value) {
  if (!value) return "";
  return String(value)
    .split(";")
    .map((seg) => seg.trim())
    .filter(Boolean)
    .map((seg) => {
      const m = /^(type|dropdown|title|question)\b( =)?(.*)$/.exec(seg);
      if (!m) return seg[0].toUpperCase() + seg.slice(1);
      const [, source, eq, rest] = m;
      return eq ? `${sourceLabel(source)}:${rest}` : `${sourceLabel(source)}${rest}`;
    })
    .join("; ");
}

/** ACC user ID -> display name (lookups from GET /api/lookups). IDs are never shown (user rule). */
export function userName(id, people) {
  if (id === null || id === undefined || id === "") return "";
  return people?.[id] || "Unknown user";
}

const MEMBER_KIND = { role: "Role", company: "Company" };

/** One assignee-like entry ({id, type, name?} or a bare id) -> display text. */
function memberLabel(entry, people) {
  if (entry === null || entry === undefined || entry === "") return "";
  if (typeof entry !== "object") return userName(String(entry), people);
  const id = entry.id ?? "";
  const kind = MEMBER_KIND[String(entry.type || "").toLowerCase()];
  const name = entry.name || (id ? people?.[id] : "");
  if (name) return String(name);
  if (kind) return kind;
  return userName(id, people);
}

const asList = (value) => (Array.isArray(value) ? value : [value]);

/** ACC user lists (assignedTo, reviewers, watchers...): [{id, type}] -> "Ann Lee, Role". */
export function userListLabel(value, people) {
  if (value === null || value === undefined) return "";
  return asList(value)
    .map((e) => memberLabel(e, people))
    .filter(Boolean)
    .join(", ");
}

/** Arrays of strings (discipline, category) -> "a, b". */
export function listLabel(value) {
  if (value === null || value === undefined) return "";
  return asList(value)
    .filter((v) => v !== null && v !== undefined && v !== "")
    .map(String)
    .join(", ");
}

/** Location ids or {id, name} -> path names ("Level 1 › Area A"); unknown -> "Unknown location". */
export function locationListLabel(value, locations) {
  if (value === null || value === undefined) return "";
  return asList(value)
    .map((e) => {
      if (e === null || e === undefined || e === "") return "";
      if (typeof e === "object") return String(e.name || locations?.[e.id] || "Unknown location");
      return String(locations?.[e] || e); // the server already resolved ids to names
    })
    .filter(Boolean)
    .join(", ");
}

/**
 * Display text for lookup-backed field types (table cells, column filters and the export);
 * undefined for any other type so callers fall through to their own formatting.
 * lookups: {people, locations}.
 */
export function formatLookupValue(value, type, lookups) {
  const t = String(type || "").toLowerCase();
  if (t === "userid") return userName(value, lookups?.people);
  if (t === "userlist") return userListLabel(value, lookups?.people);
  if (t === "list") return listLabel(value);
  if (t === "locationlist") return locationListLabel(value, lookups?.locations);
  return undefined;
}
