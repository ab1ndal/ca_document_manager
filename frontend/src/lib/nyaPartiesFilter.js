// The filter of the "NYA's company or role" picker (pure): search over the name, the people
// "seen with" it and the example numbers (case- and space-insensitive), the kind chips, the
// "Selected" toggle and the unnamed parties listed after the named ones. A chosen option is
// never dropped by a filter: the ones the filter hides are returned apart (`pinned`) so the
// picker keeps showing them.

export const PARTY_KIND_CHIPS = [
  { value: "all", label: "All" },
  { value: "company", label: "Companies" },
  { value: "role", label: "Roles" },
  { value: "user", label: "People" },
];

const UNNAMED = [
  ["company", /^unnamed company( \d+)?$/i],
  ["role", /^unnamed role( \d+)?$/i],
  ["user", /^unnamed person( \d+)?$/i],
];

/** Lowercase, without any whitespace (so "Jane  Doe" and "janedoe" match). */
export const compact = (s) => String(s ?? "").toLowerCase().replace(/\s+/g, "");

/** True for the server's placeholder names ("Unnamed company 3"). */
export const isUnnamed = (option) => UNNAMED.some(([, re]) => re.test(String(option?.name ?? "").trim()));

/**
 * The option's kind: the server's `kind` when it sends one, else read from an unnamed
 * placeholder name; null when it can't be told (a named option without `kind`).
 */
export function partyKind(option) {
  if (["company", "role", "user"].includes(option?.kind)) return option.kind;
  const name = String(option?.name ?? "").trim();
  const hit = UNNAMED.find(([, re]) => re.test(name));
  return hit ? hit[0] : null;
}

/** Kind chips are offered only when every option's kind is known (never a guess). */
export const kindsKnown = (options) => options.length > 0 && options.every((o) => partyKind(o) !== null);

const haystack = (o) =>
  [o?.name, ...(Array.isArray(o?.seenWith) ? o.seenWith : []), ...(Array.isArray(o?.examples) ? o.examples : [])]
    .filter((x) => typeof x === "string" && x)
    .map(compact)
    .join("|");

/** Each word of the query must appear somewhere (name, a "seen with" name or an example). */
export function matchesQuery(option, query) {
  const words = String(query ?? "").trim().split(/\s+/).map(compact).filter(Boolean);
  if (!words.length) return true;
  const hay = haystack(option);
  return words.every((w) => hay.includes(w)) || hay.includes(compact(query));
}

/** Counts per kind chip ("all" included), over the options matching the search only. */
export function kindCounts(options, query) {
  const out = { all: 0, company: 0, role: 0, user: 0 };
  for (const o of options) {
    if (!matchesQuery(o, query)) continue;
    out.all += 1;
    const k = partyKind(o);
    if (k) out[k] += 1;
  }
  return out;
}

/** Named options first, unnamed after; the server's order kept within each part. */
export function namedFirst(options) {
  return [...options.filter((o) => !isUnnamed(o)), ...options.filter((o) => isUnnamed(o))];
}

/**
 * `{shown, pinned, total, matching}`: `shown` = the options passing every filter (named
 * first), `pinned` = chosen options the filter hides (kept visible apart), `matching` =
 * shown.length, `total` = all options.
 * filter: {query, kind: "all"|"company"|"role"|"user", selectedOnly, hideUnnamed}
 */
export function filterParties(options, chosen, filter = {}) {
  const list = Array.isArray(options) ? options : [];
  const has = (o) => !!chosen && chosen.has(o.ref);
  const { query = "", kind = "all", selectedOnly = false, hideUnnamed = false } = filter;
  const passes = (o) =>
    matchesQuery(o, query) &&
    (kind === "all" || partyKind(o) === kind) &&
    (!selectedOnly || has(o)) &&
    (!hideUnnamed || !isUnnamed(o));
  const ordered = namedFirst(list);
  const shown = ordered.filter(passes);
  const pinned = ordered.filter((o) => has(o) && !passes(o));
  return { shown, pinned, total: list.length, matching: shown.length };
}

/** True when any filter narrows the list. */
export const isFiltering = (f = {}) =>
  !!String(f.query ?? "").trim() || (f.kind && f.kind !== "all") || !!f.selectedOnly || !!f.hideUnnamed;

/** "12 of 368" (or "368" when nothing filters). */
export const resultCountText = ({ matching, total }, filtering) =>
  filtering ? `${matching} of ${total}` : `${total}`;
