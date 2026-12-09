// "What this view lists": the view's rule in one sentence (Edit views, Table columns), and the
// small label form's helpers. Every word comes from here.

import { DEFAULT_KIND, normalizeKind } from "./itemKinds.js";

const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v);

/** The view's label preset ({preset: "label", tagSet, value, where}) or null. */
export function labelPreset(view) {
  const p = view?.rulePreset;
  return isObject(p) && p.preset === "label" && Array.isArray(p.where) && p.where.length ? p : null;
}

export const WHAT_TITLE = "What this view lists";
export const everyItem = (noun = "RFI") => `Every ${noun} NYA took part in.`;
export const CHANGE_RULE = "Change";
export const EDIT_AS_CUSTOM = "Edit as custom conditions";
export const EDIT_AS_CUSTOM_CONFIRM =
  "Turn this rule into custom conditions? The view keeps listing the same items, but it is no longer a label view, so this form won't open it again.";
export const EDIT_AS_CUSTOM_OFF =
  "Custom conditions can't start from this rule yet: the app can't show it as conditions. Change the label or the places instead.";
export const EDIT_AS_CUSTOM_SAVE_FIRST =
  "Save your label change first: custom conditions start from the saved rule.";
export const labelFormHelp = (noun = "RFIs") =>
  `When these places disagree, or the label is only in the question, the ${noun} go to Needs review.`;
export const WHERE_REQUIRED = "Tick at least one place where the label may appear.";
export const LABEL_REQUIRED = "Pick a label.";
export const NO_LABEL_FIELD = "This project has no label field";

/**
 * Why a place can't be ticked on, else "": the label field when the project's catalog has
 * none (`schema.hasLabelField` false; unknown = offered). A ticked one can still be unticked.
 */
export const placeOffReason = (placeId, schema, ticked = false) =>
  placeId === "field" && !ticked && schema?.hasLabelField === false ? NO_LABEL_FIELD : "";

/** The places a label may appear, in their fixed order (the first ticked one is the reference). */
export const LABEL_PLACES = [
  { id: "field", label: "The label field", words: "the label field" },
  { id: "type", label: "The type", words: "the type" },
  { id: "title", label: "The title", words: "the title" },
];

/** The places the form offers for a kind: submittals only by title. */
export const labelPlaces = (kind = DEFAULT_KIND) =>
  normalizeKind(kind) === "submittal" ? LABEL_PLACES.filter((p) => p.id === "title") : LABEL_PLACES;

const joinOr = (parts) =>
  parts.length <= 1 ? parts.join("") : `${parts.slice(0, -1).join(", ")} or ${parts[parts.length - 1]}`;

const findSet = (id, schema) => (Array.isArray(schema?.tagSets) ? schema.tagSets : []).find((t) => t?.id === id) ?? null;

/** A label in the project's word, e.g. "INC 3" (the tag set's name + the value). */
export function labelText(tagSetId, value, schema = null) {
  const word = findSet(tagSetId, schema)?.name || String(tagSetId ?? "").toUpperCase();
  return `${word} ${value ?? ""}`.trim();
}

/** The values a label may take: the tag set's range, as [{value, label}]. */
export function labelOptions(tagSetId, schema) {
  const set = findSet(tagSetId, schema);
  const from = Number(set?.from);
  const to = Number(set?.to);
  if (!Number.isInteger(from) || !Number.isInteger(to) || to < from) return [];
  const out = [];
  for (let n = from; n <= to && out.length < 200; n += 1) out.push({ value: n, label: labelText(tagSetId, n, schema) });
  return out;
}

/** Words for a stored label outside the tag set's range (kept, never shown blank). */
export const OUTSIDE_LABEL_SET = "not in the label set";

/**
 * The label form's choices: the tag set's range, plus the stored `value` when it lies outside
 * it ("INC 8 (not in the label set)"), so the form shows what the view holds instead of a blank.
 */
export function labelChoices(tagSetId, value, schema) {
  const options = labelOptions(tagSetId, schema);
  if (!Number.isInteger(value) || options.some((o) => o.value === value)) return options;
  return [...options, { value, label: `${labelText(tagSetId, value, schema)} (${OUTSIDE_LABEL_SET})`, outside: true }];
}

/** A preset's sentence built here (when the server sends no `baseSummary`). */
export function presetSentence(preset, ui = {}, schema = null) {
  const noun = ui.countMany || "RFIs";
  const label = labelText(preset.tagSet, preset.value, schema);
  const places = LABEL_PLACES.filter((p) => preset.where.includes(p.id)).map((p) => p.words);
  const first = `${noun} labelled ${label} in ${joinOr(places)}.`;
  if (places.length > 1) {
    return `${first} ${noun} where these disagree, or that mention ${label} only in the question, go to Needs review.`;
  }
  return `${first} ${noun} that mention ${label} only in the question go to Needs review.`;
}

/** Whether the view's narrowing filter holds any condition. */
export function hasNarrowing(view) {
  const root = view?.filter?.root;
  if (!isObject(root)) return false;
  const kids = root.all ?? root.any;
  return Array.isArray(kids) ? kids.length > 0 : true;
}

/**
 * The view's rule in one sentence (read-only): the server's `baseSummary` first, else built
 * from `rulePreset`, else "Every RFI NYA took part in."; a narrowing adds "Also only: ...".
 */
export function ruleSentence(view, ui = {}, schema = null) {
  if (!view) return "";
  const server = typeof view.baseSummary === "string" ? view.baseSummary.trim() : "";
  const preset = labelPreset(view);
  const text = server || (preset ? presetSentence(preset, ui, schema) : "") || everyItem(ui.countOne || "RFI");
  const narrow = hasNarrowing(view) && typeof view.filterSummary === "string" ? view.filterSummary.trim() : "";
  return narrow ? `${text} Also only: ${narrow}` : text;
}

/** Tick or untick a place, keeping the fixed order label field -> type -> title. */
export function togglePlace(preset, place, on) {
  const set = new Set(preset.where);
  if (on) set.add(place);
  else set.delete(place);
  return { ...preset, where: LABEL_PLACES.map((p) => p.id).filter((id) => set.has(id)) };
}

/** Why a preset can't be saved, in words, or "". */
export function presetProblem(preset) {
  if (!Number.isInteger(preset?.value)) return LABEL_REQUIRED;
  if (!Array.isArray(preset.where) || preset.where.length === 0) return WHERE_REQUIRED;
  return "";
}

/**
 * The conditions "Edit as custom conditions" starts from: the stored rule when it is raw
 * conditions (a setup-built rule the server recognised as a label rule), else the server's
 * expansion of the stored preset (`view.ruleConditions`); null when neither exists (the
 * server could not expand it, e.g. a range too wide for one rule).
 */
export function customStart(view) {
  const base = view?.baseFilter;
  const raw = isObject(base) && isObject(base.include) ? base : view?.ruleConditions;
  if (!isObject(raw) || !isObject(raw.include)) return null;
  return { include: raw.include, review: isObject(raw.review) ? raw.review : null };
}

const presetCore = (p) => JSON.stringify([p?.tagSet, p?.value, p?.where]);

/**
 * "Edit as custom conditions" for the label form: `{start, off}`. The conditions come from
 * the saved rule only, so an edited label (value or places) must be saved first: converting
 * it would silently bring back the saved rule's conditions.
 */
export function customStartFor(view, draftPreset) {
  if (draftPreset && presetCore(draftPreset) !== presetCore(view?.rulePreset)) {
    return { start: null, off: EDIT_AS_CUSTOM_SAVE_FIRST };
  }
  const start = customStart(view);
  return { start, off: start ? "" : EDIT_AS_CUSTOM_OFF };
}
