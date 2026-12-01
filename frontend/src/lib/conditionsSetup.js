// Setup → Scope, Received by NYA, Tags: client checks for a tag set draft (mirroring the
// server's TagSet rules; the server still checks everything), the live parse box's findings in
// words, and copy for the settings API's error codes. No raw ids or codes reach the UI.

import { isOpaqueId } from "./fieldCatalog.js";
import { describeSetupError } from "./setup.js";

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
    case "conditions_not_enabled":
      return "These settings become editable when this project switches to the new filters.";
    default:
      return describeSetupError(err);
  }
}
