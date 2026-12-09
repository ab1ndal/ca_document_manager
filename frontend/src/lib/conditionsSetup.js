// Setup → Scope, Received by NYA, Tags: client checks for a tag set draft (mirroring the
// server's TagSet rules; the server still checks everything), the live parse box's findings in
// words, and copy for the settings API's error codes. No raw ids or codes reach the UI.

import { isOpaqueId } from "./fieldCatalog.js";
import { describeSetupError } from "./setup.js";
import { DEFAULT_KIND, normalizeKind } from "./itemKinds.js";

const MAX_WORD_LENGTH = 20;
const MIN_VALUE = 1;
const MAX_VALUE = 999;

const fold = (s) => String(s ?? "").trim().replace(/\s+/g, " ").toLowerCase();
const isWhole = (v) => Number.isInteger(v) && v >= MIN_VALUE && v <= MAX_VALUE;

function misspellingsError(word, misspellings) {
  const seen = new Set();
  for (const m of Array.isArray(misspellings) ? misspellings : []) {
    const folded = fold(m);
    if (!folded) return "Remove the empty misspelling.";
    if (folded === fold(word)) return `“${String(m).trim()}” is the tag word itself.`;
    if (seen.has(folded)) return `“${String(m).trim()}” is listed twice.`;
    seen.add(folded);
  }
  return null;
}

/**
 * What to fix in a tag set draft `{name, word, values: {from, to}, misspellings}`, per part:
 * {name?, word?, values?, misspellings?}; empty when it looks right.
 */
export function tagSetErrors(draft) {
  const errors = {};
  const word = String(draft?.word ?? "").trim();
  if (!String(draft?.name ?? "").trim()) errors.name = "Enter a name.";
  if (!word) errors.word = "Enter the tag word, e.g. INC.";
  else if (word.length > MAX_WORD_LENGTH) errors.word = `Use at most ${MAX_WORD_LENGTH} characters.`;
  const { from, to } = draft?.values ?? {};
  if (!isWhole(from) || !isWhole(to)) errors.values = `Use whole numbers from ${MIN_VALUE} to ${MAX_VALUE}.`;
  else if (from > to) errors.values = "The first value must not be above the last.";
  const m = misspellingsError(word, draft?.misspellings);
  if (m) errors.misspellings = m;
  return errors;
}

/** POST /conditions/tags/parse findings as lines: "“INC2/INC.3” → 2, 3 (misspelled)". */
export function findingsText(findings) {
  if (!Array.isArray(findings) || findings.length === 0) return ["No tags found"];
  return findings.map((f) => {
    const values = [...(f.values ?? [])].sort((a, b) => a - b).join(", ");
    return `“${f.raw}” → ${values}${f.kind === "misspelled" ? " (misspelled)" : ""}`;
  });
}

/**
 * User-facing text for a settings API failure (an error from the api wrapper, or a plain
 * `{error}` body); anything else gets the setup page's wording.
 */
export function settingsErrorText(err) {
  const body = err?.body ?? err;
  switch (body?.error) {
    case "stale_settings":
      return "Someone else changed this — reload to see their version.";
    case "tag_set_in_use": {
      const name = typeof body.name === "string" && body.name.trim() && !isOpaqueId(body.name.trim())
        ? body.name.trim()
        : "This tag set";
      return `${name} is used by a view or setting and can't be removed.`;
    }
    case "invalid_tag_set": {
      const lines = (Array.isArray(body.messages) ? body.messages : []).filter((m) => typeof m === "string" && m.trim());
      return lines.length
        ? `These tag sets don't fit a view's rule: ${lines.join("; ")}`
        : "These tag sets don't fit a view's rule. Check the word and the range.";
    }
    case "conditions_not_enabled":
      return "These settings become editable when this project switches to the new filters.";
    default:
      return describeSetupError(err);
  }
}

// ---- Scope, Received by NYA and Tags: gate, stored shapes, try-it bodies, parse box ----------

export const MAX_TAG_SETS = 20;
export const PARSE_DELAY_MS = 400;

/** Editable only for people who may edit settings AND once the project uses the new filters. */
export const settingsEditable = (canEditSettings, mode) => canEditSettings === true && mode === "conditions";

/** The line shown above a read-only section; null when it is editable. */
export function settingsReadOnlyNote(canEditSettings, mode) {
  if (settingsEditable(canEditSettings, mode)) return null;
  if (mode !== "conditions") return settingsErrorText({ error: "conditions_not_enabled" });
  return "You can view these settings; only a project manager can change them.";
}

const isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const isCondition = (v) => isObj(v) && isObj(v.root);
const GROUP_KEYS = ["all", "any", "none"];
const isBareRoot = (v) => isObj(v) && !("root" in v) && GROUP_KEYS.some((k) => Array.isArray(v[k]));

/** A stored condition: either `{v, kind, root}` or a bare root group (`{all: [...]}`); null otherwise. */
function toCondition(v) {
  if (isCondition(v)) return v;
  return isBareRoot(v) ? { v: 1, kind: DEFAULT_KIND, root: v } : null;
}

/** Writes `cond` back in the form `stored` had (a bare root stays bare). */
const likeStored = (stored, cond) => (isBareRoot(stored) ? cond.root : cond);

/** The scope document is the condition, or `{rfi: condition}` (either form); anything else reads as none. */
export function scopeCondition(value) {
  return toCondition(value?.rfi) ?? toCondition(value);
}

/** The scope document to save: keeps the stored wrapper and form; null starts from `{rfi: cond}`. */
export function withScopeCondition(value, cond) {
  if (toCondition(value) && !isObj(value?.rfi)) return likeStored(value, cond);
  return { ...(isObj(value) ? value : {}), rfi: likeStored(value?.rfi, cond) };
}

/** The effective received definition when none is stored (backend history.DEFAULT_RECEIVED). */
export const DEFAULT_RECEIVED = {
  v: 1,
  kind: DEFAULT_KIND,
  when: "first_true_in_history",
  condition: { all: [{ field: "assignedTo", op: "in", values: [{ ref: "connection" }] }] },
  fallback: ["openedAt", "createdAt"],
};

/** The received definition's condition (stored as a bare root), or null. */
export const receivedCondition = (value) => toCondition(value?.condition);

/** The received definition to save: only the condition changes; a missing document starts from the default. */
export function withReceivedCondition(value, cond) {
  const base = isObj(value) && value.when ? value : DEFAULT_RECEIVED;
  return { ...base, condition: likeStored(base.condition, cond) };
}

/** "Opened date, then Created date" for the fallback field keys, by name (unknown keys are skipped). */
export function fallbackText(fallback, schema) {
  const names = (Array.isArray(fallback) ? fallback : [])
    .map((key) => (schema?.fields ?? []).find((f) => f.key === key)?.name)
    .filter((n) => typeof n === "string" && n.trim() && !isOpaqueId(n.trim()));
  return names.length ? names.join(", then ") : null;
}

/**
 * Request body for POST /conditions/try for a scope or received draft; null while it has checks
 * to pass. Received sends the whole definition (`doc` = the stored one), scope the condition.
 */
export function setupTryBody(target, cond, hasErrors, doc, kind = DEFAULT_KIND) {
  if (hasErrors || !isCondition(cond)) return null;
  const k = normalizeKind(kind);
  if (target === "received") return { kind: k, target, definition: withReceivedCondition(doc, cond) };
  return { kind: k, target, condition: cond };
}

/**
 * A 409 stale_settings answer as what to do: adopt the server's {version, value} and drop the
 * draft (a draft is never saved over someone else's change). null for any other error.
 */
export function staleOutcome(err) {
  const body = err?.body ?? err;
  if (body?.error !== "stale_settings") return null;
  return {
    version: body.version,
    value: body.value ?? null,
    message: "Someone else changed this. Their version is shown now and your edits were not saved.",
  };
}

/** The tag sets of a tags document (a list, or `{tagSets: [...]}`). */
export function tagSetsOf(value) {
  const list = Array.isArray(value) ? value : Array.isArray(value?.tagSets) ? value.tagSets : [];
  return list.filter(isObj).map((s) => ({
    id: s.id,
    name: s.name ?? "",
    word: s.word ?? "",
    values: { from: s.values?.from ?? 1, to: s.values?.to ?? 1 },
    misspellings: Array.isArray(s.misspellings) ? s.misspellings.map(String) : [],
  }));
}

/** The tags document to save, in the shape it came in. */
export const withTagSets = (value, sets) =>
  isObj(value) && !Array.isArray(value) ? { ...value, tagSets: sets } : sets;

/** A blank set; its id is made from the name when it is first saved (see assignTagSetIds). */
export const newTagSet = () => ({ id: null, name: "", word: "", values: { from: 1, to: 6 }, misspellings: [] });

const slug = (s) => String(s).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 30);

/**
 * Gives every unsaved set an id from its name, unique among the others and never one of
 * `savedSets` (the stored list), so a set removed in this draft cannot hand its id - and the
 * filters that name it - to a new set.
 */
export function assignTagSetIds(sets, savedSets = []) {
  const taken = new Set([...sets, ...(Array.isArray(savedSets) ? savedSets : [])].map((s) => s?.id).filter(Boolean));
  return sets.map((s) => {
    if (s.id) return s;
    const base = slug(s.name) || "tags";
    let id = base;
    for (let n = 2; taken.has(id); n += 1) id = `${base}-${n}`;
    taken.add(id);
    return { ...s, id };
  });
}

/** Two sets may not share a name; returns the message or null. */
export function duplicateNameError(sets) {
  const seen = new Set();
  for (const s of sets) {
    const n = fold(s.name);
    if (n && seen.has(n)) return `Two tag sets are called “${n}”.`;
    seen.add(n);
  }
  return null;
}

/** Misspellings box text <-> list: one per line (commas also split). */
export const misspellingsFromText = (text) =>
  String(text ?? "").split(/[\n,]/).map((s) => s.trim()).filter(Boolean);
export const misspellingsToText = (list) => (Array.isArray(list) ? list.join("\n") : "");

/** Whole-list problem for a tags save: the first set with a problem, named; else null. */
export function tagSetsProblem(sets) {
  if (sets.length > MAX_TAG_SETS) return `Use at most ${MAX_TAG_SETS} tag sets.`;
  for (const s of sets) {
    const first = Object.values(tagSetErrors(s))[0];
    if (first) return `${String(s.name ?? "").trim() || "A tag set"}: ${first}`;
  }
  return duplicateNameError(sets);
}

/** The live parse box's lines: a set not saved yet, nothing typed, or the findings. */
export function parseBoxText(text, saved, findings) {
  if (!saved) return ["Save this tag set to try it on text."];
  if (!String(text ?? "").trim()) return ["Type some text, e.g. a title, to see which tags are found."];
  return findings == null ? [] : findingsText(findings);
}
