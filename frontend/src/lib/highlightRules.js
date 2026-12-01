// Highlight rules editor: the pure view-model over GET /highlight-rules JSON ({rules, palette,
// canEdit}). Rows carry names, color names, the server's plain-language summary and who last
// changed the rule; draft checks mirror the server's rule model (the server still checks
// everything). A rule id is only a list key, never shown; swatch colors are the component's job.

import { formatShortDateTime } from "./dates.js";
import { isOpaqueId } from "./fieldCatalog.js";
import { describeSetupError } from "./setup.js";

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
  const at = formatShortDateTime(rule.updatedAt);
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
