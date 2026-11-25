// Human-readable labels for raw API values (ACC status enums, classifier sources, user IDs).
// Shared by the table, the review panel and the Excel export so the same value reads the same
// everywhere. Unknown values fall back to a readable form instead of disappearing.

const STATUS = {
  draft: "Draft",
  submitted: "Submitted",
  open: "Open",
  openrev1: "Open (Rev. 1)",
  openrev2: "Open (Rev. 2)",
  answered: "Answered",
  rejected: "Rejected",
  closed: "Closed",
  void: "Void",
};

/** "camelCase2" -> "Camel case 2" (fallback for enum values we have no label for). */
function humanize(value) {
  const words = String(value)
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z0-9])/g, "$1 $2")
    .trim()
    .toLowerCase();
  return words ? words[0].toUpperCase() + words.slice(1) : "";
}

/** ACC RFI / response status: "openRev1" -> "Open (Rev. 1)". */
export function statusLabel(value) {
  if (value === null || value === undefined || value === "") return "";
  return STATUS[String(value).toLowerCase()] ?? humanize(value);
}

// Classifier evidence sources (backend/classify.py SOURCES) and the custom-search marker.
const SOURCES = {
  type: "RFI type",
  dropdown: "Increment field",
  title: "Title",
  question: "Question",
  text: "Search text",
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
 * never touched: "Increment field: INC 3; Title disagrees".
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

/** ACC user ID -> display name; unknown IDs stay recognisable as IDs. */
export function userName(id, userMap) {
  if (id === null || id === undefined || id === "") return "";
  return userMap?.[id] || `ID: ${id}`;
}
