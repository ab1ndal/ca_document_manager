// NYA columns: team-defined columns kept in our database, never in ACC (backend
// `internal_columns.py`). A column is keyed `nya:<id>` in a view's saved columns and in rows.
// Every word a reader sees comes from here: option labels, never option ids; dates MM/DD/YYYY.
// Display, validation and sort mirror the server (`display_value`, `validate_value`,
// `sort_key`) so the table, filters and export agree with what the server stores.

export const NYA_PREFIX = "nya:";
export const NYA_CATEGORY = "nya";
export const LIMITS = { text: 500, notes: 10000, name: 80, option: 80, options: 100 };
const MAX_NUMBER = 1e15;
const ID_RE = /^[a-z0-9][a-z0-9-]{0,39}$/;
const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** The types a column can be created with, in words (Person is phase 2: not offered). */
export const TYPE_WORDS = { text: "Text", notes: "Notes", date: "Date", choice: "Choice", yesno: "Yes/No", number: "Number" };

/** A choice cell whose column definition isn't loaded: never show the stored option id. */
export const NOT_LOADED = "Not loaded";
export const UNKNOWN_OPTION = "Unknown option";
export const RETIRED_SUFFIX = " (retired)";

/** "nya:hot" -> "hot"; anything else -> null. */
export function parseKey(key) {
  if (typeof key !== "string" || !key.startsWith(NYA_PREFIX)) return null;
  const id = key.slice(NYA_PREFIX.length);
  return ID_RE.test(id) ? id : null;
}

export const isNyaKey = (key) => typeof key === "string" && key.startsWith(NYA_PREFIX);

const live = (c) => c && !c.archivedAt;

/** The columns a view may list: live project-scope ones plus the view's own. */
export function columnsForView(all, viewId) {
  return (Array.isArray(all) ? all : []).filter(
    (c) => live(c) && (c.scope === "project" || (c.scope === "view" && viewId != null && c.viewId === viewId))
  );
}

/** A column as a picker / table field. */
export function internalField(column) {
  return { key: column.key, label: column.name, type: `nya-${column.type}`, category: NYA_CATEGORY, internal: column };
}

/** The view `columns` entry that lists a column (shown), as the server writes it. */
export function viewEntry(column, order) {
  return { key: column.key, label: column.name, type: `nya-${column.type}`, category: NYA_CATEGORY, enabled: true, order };
}

/** "nya-choice" -> "choice" (a saved entry's type), else null. */
export const baseType = (type) => (typeof type === "string" && type.startsWith("nya-") ? type.slice(4) : null);

const isBlank = (v) => v === undefined || v === null;

function optionOf(column, id) {
  return (column?.options || []).find((o) => o?.id === id) ?? null;
}

const numberText = (v) => (typeof v === "number" ? String(v) : String(Number(v)));

/**
 * What a cell, filter or export shows for a stored value (null for blank). Choice: the option's
 * label ("(retired)" marked), "Unknown option" for an id the column doesn't have, "Not loaded"
 * when the options aren't known. Never an id.
 */
export function displayInternal(column, value) {
  if (isBlank(value)) return null;
  const t = column?.type;
  if (t === "choice") {
    if (!Array.isArray(column.options)) return NOT_LOADED;
    const opt = optionOf(column, value);
    if (!opt) return UNKNOWN_OPTION;
    return opt.label + (opt.retired ? RETIRED_SUFFIX : "");
  }
  if (t === "yesno") return value ? "Yes" : "No";
  if (t === "number") return numberText(value);
  if (t === "date") {
    const m = typeof value === "string" ? DATE_RE.exec(value) : null;
    return m ? `${m[2]}/${m[3]}/${m[1]}` : String(value);
  }
  return String(value);
}

/** What a header filter matches: the shown text, "" for blank. */
export const internalFilterText = (column, value) => displayInternal(column, value) ?? "";

const MESSAGES = {
  bad_text: "Enter text.",
  too_long: null, // by type, below
  bad_date: "Enter a real date between 1900 and 2199.",
  bad_number: "Enter a number (up to 1,000,000,000,000,000).",
  bad_yesno: "Pick Yes or No.",
  unknown_option: "Pick one of the options.",
  retired_option: "That option is retired. Pick another one.",
};

const fail = (code, type) => ({
  ok: false,
  code,
  message:
    code === "too_long"
      ? type === "notes" ? "Notes can be up to 10,000 characters." : "Text can be up to 500 characters."
      : MESSAGES[code] ?? "This value can't be saved.",
});

function realDate(s) {
  const m = DATE_RE.exec(s);
  if (!m) return false;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  if (y < 1900 || y > 2199 || mo < 1 || mo > 12 || d < 1) return false;
  return d <= new Date(Date.UTC(y, mo, 0)).getUTCDate();
}

/**
 * An editor's raw value -> {ok: true, value} (null clears) | {ok: false, code, message}, with
 * the server's rules and codes. Number also takes the text of a number input.
 */
export function validateInternal(column, raw) {
  const t = column?.type;
  if (raw === null || raw === undefined) return { ok: true, value: null };
  if (t === "text" || t === "notes") {
    if (typeof raw !== "string") return fail("bad_text", t);
    let v;
    if (t === "text") v = raw.replace(/\r\n|[\r\n\t]/g, " ").trim();
    else v = raw.trim() ? raw.replace(/\s+$/, "") : "";
    if (!v) return { ok: true, value: null };
    if (v.length > LIMITS[t]) return fail("too_long", t);
    return { ok: true, value: v };
  }
  if (t === "date") {
    if (raw === "") return { ok: true, value: null };
    if (typeof raw !== "string" || !realDate(raw)) return fail("bad_date", t);
    return { ok: true, value: raw };
  }
  if (t === "number") {
    let n = raw;
    if (typeof raw === "string") {
      if (!raw.trim()) return { ok: true, value: null };
      n = /^\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*$/.test(raw) ? Number(raw) : NaN;
    }
    if (typeof n !== "number" || !Number.isFinite(n) || Math.abs(n) > MAX_NUMBER) return fail("bad_number", t);
    return { ok: true, value: n };
  }
  if (t === "yesno") {
    if (typeof raw !== "boolean") return fail("bad_yesno", t);
    return { ok: true, value: raw };
  }
  if (t === "choice") {
    if (raw === "") return { ok: true, value: null };
    const opt = typeof raw === "string" ? optionOf(column, raw) : null;
    if (!opt) return fail("unknown_option", t);
    if (opt.retired) return fail("retired_option", t);
    return { ok: true, value: raw };
  }
  return fail("unknown", t);
}

/** Stored-value equality (server `same_value`): a boolean never equals a number; blank = blank. */
export function sameInternalValue(a, b) {
  if (isBlank(a) || isBlank(b)) return isBlank(a) && isBlank(b);
  if (typeof a === "boolean" || typeof b === "boolean") return a === b;
  return typeof a === typeof b && a === b;
}

/** Sort key of a stored value (server `sort_key`); null = blank. */
function sortKey(column, value) {
  if (isBlank(value)) return null;
  const t = column?.type;
  if (t === "choice") {
    const options = column.options || [];
    const pos = options.findIndex((o) => o?.id === value);
    if (pos < 0) return [2, 0];
    return [options[pos].retired ? 1 : 0, pos];
  }
  if (t === "number") return [0, Number(value)];
  if (t === "yesno") return [0, value ? 0 : 1];
  return [0, String(value).toLocaleLowerCase()];
}

function compareKeys(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const x = a[i];
    const y = b[i];
    if (x === y) continue;
    if (typeof x === "string" && typeof y === "string") {
      const c = x.localeCompare(y);
      if (c) return c;
      continue;
    }
    return x < y ? -1 : 1;
  }
  return 0;
}

/**
 * AG Grid comparator `(a, b, nodeA, nodeB, isDescending)` sorting on what the cell shows (option
 * order, numbers numerically, Yes before No, text case-insensitively); blanks last both ways.
 */
export function internalComparator(column) {
  return (a, b, _na, _nb, isDescending) => {
    const ka = sortKey(column, a);
    const kb = sortKey(column, b);
    if (ka === null || kb === null) {
      if (ka === kb) return 0;
      const blankLast = ka === null ? 1 : -1;
      return isDescending ? -blankLast : blankLast;
    }
    return compareKeys(ka, kb);
  };
}

const blank = (v) => v === null || v === undefined || (typeof v === "string" && !v.trim());
const SUGGESTED_COLUMN = "INFO/NMA/ACD/RFI";
const initials = (s) => new Set(String(s ?? "").trim().toUpperCase().split(/[,\s]+/).filter(Boolean));
const sameSet = (a, b) => a.size === b.size && [...a].every((x) => b.has(x));

/**
 * The log export's team-or-server rule (server `log_layouts.merge_team_value`, parity via
 * tests/data/log_layout_cases.json). layout: as GET /views/{v}/log-layouts answers it
 * ({team: [header], overridable: [header]}). -> {value, suggested, note}.
 */
export function mergeTeamValue(header, layout, teamDisplay, serverValue) {
  if ((layout?.team || []).includes(header)) {
    return { value: blank(teamDisplay) ? null : teamDisplay, suggested: false, note: null };
  }
  if (!(layout?.overridable || []).includes(header)) {
    return { value: serverValue, suggested: false, note: null };
  }
  if (blank(teamDisplay)) {
    return { value: serverValue, suggested: header === SUGGESTED_COLUMN && !blank(serverValue), note: null };
  }
  let note = null;
  if (header === "Engr" && !blank(serverValue) && !sameSet(initials(teamDisplay), initials(serverValue))) {
    note = `Engr: team says ${teamDisplay}, the response tag says ${serverValue}`;
  }
  return { value: teamDisplay, suggested: false, note };
}

/**
 * An export cell: a real Date (UTC midnight; write it with numFmt "mm/dd/yyyy") for an NYA date,
 * else the shown text; "-" for blank, as every other export cell.
 */
export function formatInternalForExport(column, value) {
  if (isBlank(value)) return "-";
  if (column?.type === "date" && typeof value === "string") {
    const m = DATE_RE.exec(value);
    if (m) return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  }
  return displayInternal(column, value) ?? "-";
}
