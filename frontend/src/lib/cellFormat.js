// Cell text by field type, shared by the table (cells + column filters) and the Excel export,
// so a value reads the same everywhere. Lookup-backed types (userId, userList, list,
// locationList) use the names from GET /api/lookups; unknown ids stay visible.
import { formatCalendarDate, formatDate } from "./dates.js";
import { baseType, displayInternal } from "./internalColumns.js";
import { formatLookupValue, listLabel, statusLabel, userName } from "./labels.js";

const STATUS_KEYS = new Set(["status", "previousStatus"]);
const isEmpty = (v) => v === undefined || v === null || v === "";
const fieldType = (field) => String(field?.type || "string").toLowerCase();
const isDateType = (t) => t === "date" || t === "datetime";

/** Generic arrays (no lookup type): strings joined; objects by name or id. */
export const arrayText = (value) =>
  listLabel(value.map((v) => (v && typeof v === "object" ? v.name ?? v.id ?? JSON.stringify(v) : v)));

/**
 * A submittal party list (`partylist`: `[{name, isNya, response?, open?}]`, names only, never
 * ids) as one line: "Jane Doe (NYA) – Approved; Unnamed company 1". The table filter and the
 * Excel export read the same text. Not the RFI responses (`array[object]`).
 */
export function formatPartyListForExport(value) {
  if (!Array.isArray(value)) return "";
  return value
    .filter((p) => p && typeof p === "object" && p.name)
    .map((p) => `${p.name}${p.isNya ? " (NYA)" : ""}${p.response ? ` – ${p.response}` : ""}`)
    .join("; ");
}

/**
 * Display text for a cell; also used for column filters so they match what is shown.
 * lookups: {people, locations} from GET /api/lookups, plus `internalPeople` (the view's Person
 * labels: a team shows "Eleanor Siow (ES); Jay Bell (JB) (inactive)", never an id).
 */
export function formatCell(value, field, lookups) {
  if (isEmpty(value)) return '-';
  const nya = baseType(field?.type);
  if (nya) return displayInternal(field.internal ?? { type: nya }, value, lookups?.internalPeople) ?? '-';
  const t = fieldType(field);
  if (t === "partylist") return formatPartyListForExport(value) || '-';
  if (t === "date") return formatCalendarDate(value);
  if (isDateType(t)) return formatDate(value);
  const looked = formatLookupValue(value, t, lookups);
  if (looked !== undefined) return looked || '-';
  if (t === 'number' || t === 'int') return String(Number(value));
  if (t === 'boolean') return value ? 'Yes' : 'No';
  if (STATUS_KEYS.has(field?.key)) return statusLabel(value);
  if (Array.isArray(value)) return arrayText(value) || '-';
  return String(value);
}

const toTime = (v) => {
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? 0 : d.getTime();
};

const bestTime = (obj) => Math.max(toTime(obj?.updatedAt), toTime(obj?.createdAt));

/**
 * Excel cell text by field type; used for every sheet so values look the same everywhere.
 * lookups: {people, locations} from GET /api/lookups.
 */
export function makeExportFormatter(lookups) {
  const formatResponsesForExport = (arr) => {
    if (!Array.isArray(arr) || arr.length === 0) return "-";
    const sorted = [...arr].sort((a, b) => bestTime(b) - bestTime(a));
    const lines = sorted.map((item) => {
      const timeRaw = item.updatedAt || item.createdAt;
      const time = timeRaw ? formatDate(timeRaw) : "";
      const createdBy = item.createdBy || "";
      const name = userName(createdBy, lookups?.people);
      const status = statusLabel(item.status);
      const text = item.text || "";
      return `${time ? `[${time}] ` : ""}${status ? `(${status}) ` : ""}${name ? `${name}: ` : ""}${text}`.trim();
    });
    return lines.join("\n\n");
  };

  return function formatCellForExport(value, fieldType) {
    if (value === undefined || value === null || value === "") return "-";

    const t = String(fieldType || "string").toLowerCase();

    if (t === "date") return formatCalendarDate(value);
    if (t === "datetime") return formatDate(value);
    const looked = formatLookupValue(value, t, lookups);
    if (looked !== undefined) return looked || "-";
    if (t === "boolean") return value ? "Yes" : "No";
    if (t === "number" || t === "int") return String(Number(value));
    if (t === "array[object]") return formatResponsesForExport(value);
    if (t === "partylist") return formatPartyListForExport(value) || "-";
    if (Array.isArray(value)) return arrayText(value) || "-";
    return String(value);
  };
}
