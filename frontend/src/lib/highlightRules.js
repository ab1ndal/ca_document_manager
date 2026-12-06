// Highlight rules editor: the pure view-model over GET /highlight-rules JSON ({rules, palette,
// canEdit}). Rows carry names, color names, the server's plain-language summary and who last
// changed the rule; draft checks mirror the server's rule model (the server still checks
// everything). A rule id is only a list key, never shown; swatch colors are the component's job.

import { formatDateTime } from "./dates.js";
import { isOpaqueId } from "./fieldCatalog.js";
import { describeSetupError } from "./setup.js";
import { DEFAULT_KIND, normalizeKind } from "./itemKinds.js";

/** The author the server reports for rules migrated from the previous highlight settings. */
export const MIGRATED_BY = "Set up from the previous highlight settings";

const MAX_NAME_LENGTH = 60;
const MAX_RULES = 30;
const UNKNOWN_COLOR = "gray";

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const shownText = (s) => (typeof s === "string" && s.trim() && !isOpaqueId(s.trim()) ? s.trim() : "");
// Same folding as the server's `fold_name`: case and spacing only.
const fold = (s) => String(s ?? "").trim().split(/\s+/).join(" ").toLowerCase();
const paletteOf = (palette) => (Array.isArray(palette) ? palette.filter(isObject) : []);

function colorOf(id, palette) {
  const entries = paletteOf(palette);
  const entry = entries.find((p) => p.id === id) ?? entries.find((p) => p.id === UNKNOWN_COLOR);
  return { color: entry?.id ?? UNKNOWN_COLOR, colorName: shownText(entry?.name) || "Gray" };
}

function changedText(rule) {
  const by = shownText(rule.updatedBy);
  const at = formatDateTime(rule.updatedAt);
  if (by === MIGRATED_BY) return at ? `${by}, ${at}` : by;
  if (by) return at ? `Last changed by ${by}, ${at}` : `Last changed by ${by}`;
  return at ? `Last changed ${at}` : "";
}

/** The list's rows, in the server's priority order. */
export function ruleRows(payload) {
  const rules = Array.isArray(payload?.rules) ? payload.rules.filter(isObject) : [];
  const canEdit = payload?.canEdit === true;
  return rules.map((rule) => ({
    id: rule.id,
    name: shownText(rule.name) || "Unnamed rule",
    ...colorOf(rule.color, payload?.palette),
    enabled: rule.enabled === true,
    summary: typeof rule.summary === "string" ? rule.summary : "",
    changedText: changedText(rule),
    warnings: (Array.isArray(rule.warnings) ? rule.warnings : [])
      .filter((w) => typeof w === "string" && w.trim())
      .map((w) => `This rule can't be checked right now: ${w.trim()}`),
    canEdit,
  }));
}

/**
 * What to fix in a draft `{id, name, color}` (id null for a new rule): {name?, color?}; empty
 * when it looks right. `rules` = the project's rules, `palette` = the payload's palette.
 */
export function validateDraft(draft, rules, palette) {
  const errors = {};
  const name = String(draft?.name ?? "").trim();
  if (!name) errors.name = "Enter a name.";
  else if ([...name].length > MAX_NAME_LENGTH) errors.name = `Use at most ${MAX_NAME_LENGTH} characters.`;
  else if (/\p{C}/u.test(name)) errors.name = "Remove tabs, line breaks and other hidden characters.";
  else {
    const others = (Array.isArray(rules) ? rules : []).filter((r) => isObject(r) && r.id !== draft?.id);
    if (others.some((r) => fold(r.name) === fold(name))) {
      errors.name = `Another rule is already called "${name}"`;
    }
  }
  if (!paletteOf(palette).some((p) => p.id === draft?.color)) errors.color = "Choose a color.";
  return errors;
}

/** Words for a 409: someone saved this rule first, or the list was reordered. */
export function conflictText(body) {
  const b = body?.body ?? body;
  if (b?.error === "rules_changed") return "The list changed — reloaded.";
  const by = shownText(b?.rule?.updatedBy);
  const who = by && by !== MIGRATED_BY ? by : "Someone else";
  return `${who} changed this rule. Reload it to see their changes.`;
}

/** User-facing text for a highlight rules API failure. */
export function errorText(err) {
  const body = err?.body;
  switch (body?.error) {
    case "invalid_rule": {
      const messages = (Array.isArray(body.messages) ? body.messages : [])
        .filter((m) => typeof m === "string" && m.trim())
        .map((m) => m.trim().replace(/\.$/, ""));
      return messages.length ? messages.join(". ") : describeSetupError(err);
    }
    case "rule_limit":
      return `A project can have up to ${MAX_RULES} highlight rules.`;
    case "stale_rule":
    case "rules_changed":
      return conflictText(body);
    default:
      return describeSetupError(err);
  }
}

/** `ids` with the id at `from` moved to `to` (clamped); a copy, unchanged for a bad `from`. */
export function moveRule(ids, from, to) {
  const next = Array.isArray(ids) ? ids.slice() : [];
  if (!Number.isInteger(from) || from < 0 || from >= next.length) return next;
  const [moved] = next.splice(from, 1);
  const at = Math.min(Math.max(Number.isInteger(to) ? to : from, 0), next.length);
  next.splice(at, 0, moved);
  return next;
}

const COPY = " (copy)";

/** `name` cut to `max` characters (code points), without spaces left at the cut. */
const cut = (name, max) => [...name].slice(0, Math.max(0, max)).join("").trimEnd();

/**
 * The name for a duplicate of `name`: "{name} (copy)" within 60 characters (the name is cut,
 * the suffix kept); "(copy 2)", "(copy 3)"… when another rule already has that name.
 */
export function duplicateName(name, rules) {
  const base = shownText(name) || "Unnamed rule";
  const taken = new Set((Array.isArray(rules) ? rules : []).filter(isObject).map((r) => fold(r.name)));
  for (let n = 1; ; n += 1) {
    const suffix = n === 1 ? COPY : ` (copy ${n})`;
    const candidate = `${cut(base, MAX_NAME_LENGTH - [...suffix].length)}${suffix}`;
    if (!taken.has(fold(candidate))) return candidate;
  }
}

const copyCondition = (cond) => (isObject(cond) ? JSON.parse(JSON.stringify(cond)) : null);

/**
 * The editor's draft {id, version, name, color, condition, enabled} for a stored rule, or a new
 * empty rule (first palette color) when `rule` is null.
 */
export function draftFor(rule, palette) {
  if (!isObject(rule)) {
    return { id: null, version: null, name: "", color: paletteOf(palette)[0]?.id ?? UNKNOWN_COLOR, condition: null, enabled: true };
  }
  return {
    id: rule.id,
    version: rule.version ?? null,
    name: typeof rule.name === "string" ? rule.name : "",
    color: rule.color,
    condition: copyCondition(rule.condition),
    enabled: rule.enabled !== false,
  };
}

/** A new draft copying `rule` (saved at the bottom of the list). */
export function duplicateDraft(rule, rules) {
  return { ...draftFor(rule), id: null, version: null, name: duplicateName(rule?.name, rules) };
}

/**
 * The request body for a draft: POST for a new rule (no id; of `kind`, RFIs by default), else
 * PUT with its version.
 */
export function draftBody(draft, kind = DEFAULT_KIND) {
  const parts = {
    name: String(draft?.name ?? "").trim(),
    color: draft?.color,
    condition: draft?.condition,
    enabled: draft?.enabled !== false,
  };
  return draft?.id ? { version: draft.version, ...parts } : { kind: normalizeKind(kind), ...parts };
}

/** What a list row offers: nothing without edit rights; no move past either end. */
export function ruleActions(row, index, count) {
  const edit = row?.canEdit === true;
  return {
    moveUp: edit && index > 0,
    moveDown: edit && index < count - 1,
    toggle: edit,
    edit,
    duplicate: edit && count < MAX_RULES,
    remove: edit,
  };
}

/** Shown when a save or delete finds the rule gone (someone else deleted it). */
export const REMOVED_TEXT =
  "Someone removed this rule. Your changes are still here — save them as a new rule, or cancel.";

/**
 * A failed rule write as what to do: removed (a save/delete of one rule answered 404
 * not_found — `ruleWrite`; the page confirms by reloading, since a gone project answers the
 * same), gone (any other 404: the project), stale (someone saved first; `rule` = theirs),
 * list_changed (reorder; `rules` = current list), or error (words only).
 */
export function writeOutcome(err, { ruleWrite = false } = {}) {
  const body = err?.body;
  if (err?.status === 404) {
    return ruleWrite && body?.error === "not_found"
      ? { kind: "removed", text: REMOVED_TEXT }
      : { kind: "gone", text: errorText(err) };
  }
  if (body?.error === "stale_rule") {
    if (!isObject(body.rule)) return { kind: "removed", text: REMOVED_TEXT };
    return { kind: "stale", text: conflictText(body), rule: body.rule };
  }
  if (body?.error === "rules_changed") {
    return { kind: "list_changed", text: conflictText(body), rules: Array.isArray(body.rules) ? body.rules : null };
  }
  return { kind: "error", text: errorText(err) };
}

/** True when `fresh` (a reloaded GET payload) came back and no longer has rule `id`. */
export function ruleRemoved(fresh, id) {
  if (!isObject(fresh) || !Array.isArray(fresh.rules)) return false;
  return !fresh.rules.some((r) => isObject(r) && r.id === id);
}

/**
 * An open draft after its rule's on/off switch: `toggled` = the rule as switched (its old
 * version), `fresh` = the server's answer. The draft follows (version + enabled) only when it
 * was based on the version that was switched; a draft of an older version is left alone, so
 * its Save still meets the stale warning instead of overwriting someone else's change.
 */
export function followToggle(draft, toggled, fresh) {
  if (!draft || draft.id !== toggled?.id || draft.version !== toggled?.version) return draft;
  return { ...draft, version: fresh.version, enabled: fresh.enabled };
}
