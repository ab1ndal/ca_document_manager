// The project's people (backend `people_directory.py`): NYA staff assigned from the NYA list,
// outside people and companies. Labels, status words, search and order mirror the server (parity
// via tests/data/people_label_cases.json). Every word a reader sees is a name or initials, never
// an id, email or UPN.

export const UNKNOWN_PERSON = "Unknown person";
export const UNNAMED_STAFF_LABEL = "Invited member";
export const UNNAMED_LABEL = "Unnamed person";
export const MAX_TEAM = 8; // server MAX_PERSONS_PER_VALUE
export const PERSON_ID_RE = /^[0-9a-f]{12}$/;

const STATUSES = ["active", "inactive", "firm_inactive", "former"];
const KINDS = ["staff", "outside_person", "company"];
const SUFFIX = { inactive: " (inactive)", firm_inactive: " (inactive)", former: " (left NYA)" };
const EDGE_PUNCT = " \t\r\n.,;/+&";

const clean = (v) => String(v ?? "").trim();

/** Casefolded, accents removed, whitespace collapsed (server `fold`). */
export function fold(text) {
  return String(text ?? "")
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/ß/g, "ss")
    .split(/\s+/)
    .filter(Boolean)
    .join(" ");
}

function stripEdges(s) {
  let a = 0;
  let b = s.length;
  while (a < b && EDGE_PUNCT.includes(s[a])) a++;
  while (b > a && EDGE_PUNCT.includes(s[b - 1])) b--;
  return s.slice(a, b);
}

const foldInitials = (v) => stripEdges(String(v ?? "")).split(/\s+/).join("").toUpperCase();

function firstOf(p, ...keys) {
  for (const k of keys) {
    const v = clean(p?.[k]);
    if (v) return v;
  }
  return "";
}

/** A staff person's name from NYA-list fields (server `firm_name`), "" when none. */
function firmName(p) {
  const name = firstOf(p, "nameOverride", "name_override") || firstOf(p, "displayName", "display_name");
  if (name) return name;
  return [firstOf(p, "givenName", "given_name"), firstOf(p, "surname")].filter(Boolean).join(" ");
}

function nameOf(p) {
  const name = clean(p?.name);
  return name || (p?.kind === "staff" ? firmName(p) : "");
}

/**
 * "Eleanor Siow (ES)"; a company whose name is its initials -> "HDR"; staff without a name ->
 * "Invited member"; anyone else without one -> "Unnamed person". Never an email or id.
 */
export function personLabel(p) {
  const name = nameOf(p);
  const initials = clean(p?.initials).toUpperCase();
  if (!name) return p?.kind === "staff" ? UNNAMED_STAFF_LABEL : UNNAMED_LABEL;
  if (!initials || (p?.kind === "company" && foldInitials(name) === initials)) return name;
  return `${name} (${initials})`;
}

/** " (inactive)" (on the project or at NYA), " (left NYA)", else "". */
export const displaySuffix = (status) => SUFFIX[status] ?? "";

/** Name + initials + company, folded (server `search_key`). */
export function searchKey(p) {
  return [fold(nameOf(p)), fold(p?.initials), fold(p?.company)].filter(Boolean).join(" ");
}

const cmp = (x, y) => (x < y ? -1 : x > y ? 1 : 0);

const rank = (list, v) => {
  const i = list.indexOf(v);
  return i < 0 ? list.length : i;
};

/** Active first (then inactive, inactive at NYA, left NYA), staff / outside / company, then name. */
export function comparePeople(a, b) {
  return (
    rank(STATUSES, a?.status || "active") - rank(STATUSES, b?.status || "active") ||
    rank(KINDS, a?.kind) - rank(KINDS, b?.kind) ||
    cmp(fold(nameOf(a)), fold(nameOf(b))) ||
    cmp(String(a?.id ?? ""), String(b?.id ?? ""))
  );
}


export const sortPeople = (people) => [...(people || [])].sort(comparePeople);

/**
 * null when `p` may be put on a team, else why not: "person_unnamed" (never), "person_inactive"
 * / "person_former" unless `allowInactive` (a PM / Admin who asked; the server records it).
 */
export function assignable(p, { allowInactive = false } = {}) {
  if (!nameOf(p)) return "person_unnamed";
  const status = p?.status || "active";
  if (status === "active" || allowInactive) return null;
  return status === "former" ? "person_former" : "person_inactive";
}

/** Whether the status is any kind of not-active (cells mute it, pickers hide it by default). */
export const isInactive = (status) => !!status && status !== "active" && status !== "unknown";

/**
 * The people a picker offers: named ones only, active ones unless `showInactive`, matching
 * `query` (folded name, initials or company), in `comparePeople` order.
 */
export function pickerOptions(people, { showInactive = false, query = "" } = {}) {
  const q = fold(query);
  return sortPeople(
    (people || []).filter(
      (p) =>
        assignable(p, { allowInactive: true }) === null &&
        (showInactive || !isInactive(p.status)) &&
        (!q || searchKey(p).includes(q))
    )
  );
}

/** `{id: {label, initials, status}}` (the shape of a response's `internalPeople`) from a people list. */
export function peopleMap(people) {
  const out = {};
  for (const p of people || []) {
    if (p?.id) out[p.id] = { label: personLabel(p), initials: clean(p.initials), status: p.status || "active" };
  }
  return out;
}

/** The map entry of `id`, else the "Unknown person" entry (never the id). */
export function personEntry(id, map) {
  const e = map && typeof id === "string" ? map[id] : null;
  return e && e.label ? e : { label: UNKNOWN_PERSON, initials: "", status: "unknown" };
}

/** A cell's words for one person: "Ana Zhou (AZ) (inactive)"; "Unknown person" when not mapped. */
export function personDisplay(id, map) {
  const e = personEntry(id, map);
  return e.label + displaySuffix(e.status);
}

/** The ids of a stored Person value: a list's string entries in order; a bare string as one. */
export function teamIds(value) {
  if (typeof value === "string") return value ? [value] : [];
  return Array.isArray(value) ? value.filter((v) => typeof v === "string") : [];
}

/**
 * `next` merged over `prev` (a later entry for the same id replaces the earlier one); `prev`
 * itself when nothing changes, so memoised readers keep their identity.
 */
export function mergePeopleMaps(prev, next) {
  if (!next || typeof next !== "object") return prev || {};
  let out = prev || {};
  for (const [id, e] of Object.entries(next)) {
    if (!e || typeof e !== "object") continue;
    const old = out[id];
    if (old && old.label === e.label && old.initials === e.initials && old.status === e.status) continue;
    if (out === prev || out === undefined || out === null) out = { ...(prev || {}) };
    out[id] = { label: e.label, initials: e.initials ?? "", status: e.status ?? "active" };
  }
  return out;
}

const letters = (word) =>
  String(word ?? "")
    .normalize("NFKD")
    .replace(/[^A-Za-z]/g, "")
    .toUpperCase();

/**
 * The initials the add form proposes for an outside person / company (server `pick_initials`,
 * without the numbered fallback: the server derives those): a company of one token of 1-8 letters
 * by its label ("HDR", "SCHUFF"), else the first letters of the name's parts (at most 3: the first
 * two and the last), extended with the last part's letters while `taken` holds them; "" when
 * nothing free is found (the server then picks).
 */
export function proposeInitials(kind, name, taken = []) {
  const used = new Set([...taken].filter(Boolean).map((t) => String(t).toUpperCase()));
  const parts = String(name ?? "").split(/\s+/).map(letters).filter(Boolean);
  if (!parts.length) return "";
  if (kind === "company" && String(name).trim().split(/\s+/).length === 1) {
    const label = parts[0];
    if (label.length <= 8 && !used.has(label)) return label;
  }
  const picked = parts.length > 3 ? [...parts.slice(0, 2), parts[parts.length - 1]] : parts;
  let value = picked.map((p) => p[0]).join("");
  if (!used.has(value)) return value;
  const max = kind === "company" ? 8 : 4;
  for (const ch of picked[picked.length - 1].slice(1)) {
    value += ch;
    if (value.length > max) break;
    if (!used.has(value)) return value;
  }
  return "";
}
