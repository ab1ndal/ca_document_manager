// Setup page "Views" section: the starter presets (POST /views/starter) — "All RFIs" for a
// project with no shared views, "Add project views" on any project (the admin's own tag word,
// range and view names; no default tags) — the listing summary and the "Use the label field"
// notice. Pure, so every word and request body is testable; no ids ever reach the text. Screens
// say "label" (the project's tag set supplies the word, e.g. INC 3, PH 2), never "increment":
// only a project's own field or tag names may carry that word.

import { describeSetupError } from "./setup.js";

export const VIEWS_TITLE = "Views";
/** Next to a listed view with a review pile (its base filter's review rule): what that does. */
export const REVIEW_PILE_TEXT = "Doubts go to Needs review";
export const VIEWS_DESCRIPTION ="The lists people pick from in the CA log.";
export const LEGACY_MODE_NOTE = "This project still uses the old view setup. Ask an admin to switch it.";
export const NOT_SYNCED_TEXT = "Run the first sync before creating project views.";
export const WITH_ALL_LABEL = 'Also create "All RFIs" (every RFI, labelled or not)';
export const WITH_ALL_WARNING = "RFIs that carry no label won't be in any view.";
export const WITHOUT_FIELD_LABEL = "Create without a label field";
export const USE_FIELD_LABEL = "Use the label field";
/** The starter card that makes one view per value of a tag set. */
export const LABEL_VIEWS_TITLE = "One view per label";
/** increment_field_missing: the project has no field where the team picks the label. */
export const NO_LABEL_FIELD_TEXT = "No label field found. The views can still find the label in RFI titles and types.";
export const CREATE_LABEL = "Create this";
export const NO_VIEWS_TEXT = "No views yet.";
export const ADD_INCREMENTS_LABEL = "Add project views";
/** Phase name inputs are offered up to this many phases (a rule fits at most 23; the server says). */
export const MAX_NAMED_PHASES = 30;
/** The tag set select's "type a new word" choice. */
export const NEW_TAG_SET = "";

export const DEFAULT_FORM = Object.freeze({ tagSetId: NEW_TAG_SET, word: "", from: "1", to: "", withAll: true, names: [] });

/** Whether the project's first sync has finished (the checklist's "First sync done" step). */
export function firstSyncDone(project) {
  const sync = project?.sync || {};
  return !!(sync.lastIncrementalSuccessAt || sync.lastFullSuccessAt);
}

/**
 * The starter cards, or [] without `edit_settings`. `tagSets`: the saved tag sets
 * ([{id, name}]); `syncDone`: the first sync finished; `withAll`: the increments card's
 * "All RFIs" checkbox.
 */
export function starterCards({ canEditSettings, tagSets = [], syncDone = false, withAll = true, hasViews = false, hasAllView = false }) {
  if (!canEditSettings) return [];
  const sets = Array.isArray(tagSets) ? tagSets : [];
  const increments = {
    key: "increments",
    title: LABEL_VIEWS_TITLE,
    text: "One view per phase or package, found by a label your team writes, e.g. PH 2, in the label field, the RFI type or the title. RFIs where these disagree go to Needs review.",
    button: hasViews ? ADD_INCREMENTS_LABEL : CREATE_LABEL,
    disabled: !syncDone,
    disabledText: syncDone ? null : NOT_SYNCED_TEXT,
    form: sets.length ? "select" : "inline",
    tagSetOptions: [
      ...sets.map((t) => ({ value: t.id, label: t.name || t.word || "Tag set" })),
      { value: NEW_TAG_SET, label: "A new tag word…" },
    ],
    // a project that has "All RFIs" is not offered a second one
    allLabel: hasAllView ? null : WITH_ALL_LABEL,
    warning: withAll || hasAllView ? null : WITH_ALL_WARNING,
  };
  if (hasViews) return [increments];
  return [
    {
      key: "all",
      title: "One list: All RFIs",
      text: "One list of every RFI NYA took part in.",
      button: CREATE_LABEL,
      disabled: false,
      disabledText: null,
    },
    increments,
  ];
}

/**
 * The phase values the form names ([from..to] of the chosen saved tag set, else of the typed
 * range), or [] while the range is not valid or wider than MAX_NAMED_PHASES.
 */
export function phaseValues(form, tagSets = []) {
  const saved = form?.tagSetId ? (tagSets || []).find((t) => t.id === form.tagSetId) : null;
  const from = saved ? saved.values?.from : asInt(form?.from);
  const to = saved ? saved.values?.to : asInt(form?.to);
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 1 || from > to || to - from + 1 > MAX_NAMED_PHASES) return [];
  return Array.from({ length: to - from + 1 }, (_, i) => from + i);
}

/** The word the phases are named after by default ("PH" -> "PH 1"). */
export function phaseWord(form, tagSets = []) {
  const saved = form?.tagSetId ? (tagSets || []).find((t) => t.id === form.tagSetId) : null;
  return String((saved ? saved.word : form?.word) ?? "").trim();
}

/** The default name of phase `n` ("PH 2"). */
export const defaultPhaseName = (word, n) => `${word} ${n}`.trim();

/** The id the server gives a new tag set from its word (as `assignTagSetIds`): "INC" -> "inc". */
export function tagSetSlug(word) {
  return String(word ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 30).replace(/-+$/g, "") || "tags";
}

const asInt = (value) => (/^\s*\d+\s*$/.test(String(value ?? "")) ? Number(value) : NaN);

/** Problems with the increments form before it is sent ([] = fine); the server has the last word. */
export function validateStarterForm(form, { hasTagSets = false } = {}) {
  if (hasTagSets && form?.tagSetId) return [];
  const errors = [];
  if (!String(form?.word ?? "").trim()) errors.push("Enter the tag word your team writes in RFI titles, e.g. PH.");
  const from = asInt(form?.from);
  const to = asInt(form?.to);
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 1) errors.push("From and To must be whole numbers from 1.");
  else if (from > to) errors.push("From must not be more than To.");
  return errors;
}

/**
 * The POST /views/starter body for `card` ("all" | "increments") and the increments form
 * ({tagSetId | word, from, to, withAll}). `withoutIncrementField` only after the user confirmed.
 */
export function starterRequest(card, form = {}, { withoutIncrementField = false, tagSets = [], hasAllView = false } = {}) {
  const key = typeof card === "string" ? card : card?.key;
  if (key === "all") return { preset: "all" };
  const body = form.tagSetId
    ? { preset: "increments", tagSetId: form.tagSetId }
    : { preset: "increments", tagSet: { word: String(form.word ?? "").trim(), from: asInt(form.from), to: asInt(form.to) } };
  // phase names: only when the admin typed one; a blank one keeps its default ("PH 2")
  const typed = Array.isArray(form.names) ? form.names : [];
  const values = phaseValues(form, tagSets);
  if (values.length && typed.some((n) => String(n ?? "").trim())) {
    const word = phaseWord(form, tagSets);
    body.names = values.map((n, i) => String(typed[i] ?? "").trim() || defaultPhaseName(word, n));
  }
  body.withAll = !hasAllView && form.withAll !== false;
  if (withoutIncrementField) body.withoutIncrementField = true;
  return body;
}

/**
 * The retry after `tag_set_exists` (a tag set with the typed word was saved meanwhile): the same
 * request on the saved set `match`, only when it holds the very phases typed (same from / to),
 * so every typed phase name stays with its phase number. null otherwise (the error stands and
 * the admin picks the set from the list).
 */
export function retryOnSavedTagSet(body, match) {
  const typed = body?.tagSet;
  if (!typed || !match?.id || match.values?.from !== typed.from || match.values?.to !== typed.to) return null;
  const out = { ...body, tagSetId: match.id };
  delete out.tagSet;
  return out;
}

/**
 * The tag set the increments form starts on once the saved sets are read: a chosen set that is
 * gone falls back; a project without views starts on its first saved set, one with views on "A
 * new tag word" (`NEW_TAG_SET`, always a valid choice; never switched away from once chosen).
 */
export function startingTagSet(form, sets, { hasViews = false, initial = false } = {}) {
  const ids = (sets || []).map((t) => t.id);
  const first = !hasViews && ids.length ? ids[0] : NEW_TAG_SET;
  if (form.tagSetId !== NEW_TAG_SET && !ids.includes(form.tagSetId)) return { ...form, tagSetId: first, names: [] };
  if (initial && form.tagSetId === NEW_TAG_SET && first !== NEW_TAG_SET && !String(form.word ?? "").trim()) {
    return { ...form, tagSetId: first };
  }
  return form;
}

const STARTER_MESSAGES = {
  views_exist: "Views were just created by someone else.",
  view_id_used: "Couldn't create the views. Try again.",
  conditions_not_enabled: LEGACY_MODE_NOTE,
  not_synced: NOT_SYNCED_TEXT,
  tag_set_exists: "A tag set with this word already exists. Pick it from the list.",
  duplicate_name: "A view with one of these names already exists.",
};

/**
 * Words for a failed starter request: `{message, action}`; `action` "reload" (someone else
 * created views), "withoutField" (confirm creating without the Increment field, with
 * `actionLabel`) or null.
 */
export function describeStarterError(err) {
  const body = err?.body || {};
  const code = body.error;
  if (code === "increment_field_missing") {
    // the server's message names its own field; the screen keeps the general words
    return { message: NO_LABEL_FIELD_TEXT, action: "withoutField", actionLabel: WITHOUT_FIELD_LABEL };
  }
  if (code === "invalid_tag_set") {
    const messages = Array.isArray(body.messages) ? body.messages.filter((m) => typeof m === "string") : [];
    // the server's checks say "increments" (its own word for a tag set's values): screens say labels
    const text = messages.join(" ").replace(/\bincrements\b/gi, "labels").replace(/\bincrement\b/gi, "label");
    return { message: text || "That tag set can't be used.", action: null };
  }
  if (code && STARTER_MESSAGES[code]) return { message: STARTER_MESSAGES[code], action: code === "views_exist" ? "reload" : null };
  return { message: describeSetupError(err, "Couldn't create the views — please try again."), action: null };
}

/**
 * The starter response's notices as screen words: the server's "field isn't used" warning
 * (it names its own field and why) becomes the general NO_LABEL_FIELD_TEXT; others pass.
 */
export function starterNotices(res) {
  const list = Array.isArray(res?.notices) ? res.notices.filter((n) => typeof n === "string" && n) : [];
  return [...new Set(list.map((n) => (/field isn't used to place RFIs/i.test(n) ? NO_LABEL_FIELD_TEXT : n)))];
}

export const createdToast = (n) =>`Created ${n} ${n === 1 ? "view" : "views"}.`;

/** The shared views to list (by position): [{id, name, hasReview}]. */
export function sharedViewRows(listing) {
  const views = Array.isArray(listing?.views) ? listing.views : [];
  return views
    .filter((v) => v.visibility === "shared")
    .sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
    .map((v) => ({ id: v.id, name: v.name, hasReview: v.hasReview === true }));
}

/**
 * The listing's "increment views don't use the Increment field yet" notice, or null:
 * `{text, views: [{id, version}], button, recheck}` (`button` and `recheck` only with
 * `edit_settings`: the rebuild rewrites shared views' base rules). `recheck`: the Accept/Reject
 * decisions the new rule puts up for a second look (its signature reads the Increment field), or
 * null when there are none.
 */
export function incrementRulesNotice(listing, canEditSettings) {
  const flagged = (Array.isArray(listing?.views) ? listing.views : []).filter((v) => v.rulesWithoutIncrementField === true);
  if (!flagged.length) return null;
  const text = `${flagged.length} label ${flagged.length === 1 ? "view doesn't" : "views don't"} use the label field yet.`;
  const decisions = flagged.reduce((sum, v) => sum + (Number.isInteger(v.decisionsToRecheck) ? v.decisionsToRecheck : 0), 0);
  return {
    text,
    views: flagged.map((v) => ({ id: v.id, version: v.version })),
    button: canEditSettings ? USE_FIELD_LABEL : null,
    recheck: canEditSettings && decisions > 0
      ? `The rules change, so ${decisions} Accept/Reject ${decisions === 1 ? "decision" : "decisions"} in these views will need a second look.`
      : null,
  };
}

/**
 * The listing's note for increment views whose tag set has more phases than a rule with the
 * Increment field holds (`incrementFieldTooMany`): they can't be upgraded. null when none.
 */
export function tooManyPhasesNotice(listing) {
  const views = (Array.isArray(listing?.views) ? listing.views : []).filter((v) => v.incrementFieldTooMany === true);
  if (!views.length) return null;
  const said = Array.isArray(listing?.notices) ? listing.notices.find((n) => typeof n === "string" && /more phases than/.test(n)) : null;
  return `${views.length} label ${views.length === 1 ? "view has" : "views have"} more labels than a rule with the label field can hold${capWords(said)}: they keep finding the label in titles and types.`;
}

// The server's words name the cap ("(up to 6)"); the screen keeps the number, not the words.
function capWords(text) {
  const m = typeof text === "string" ? text.match(/\(up to (\d+)\)/) : null;
  return m ? ` (up to ${m[1]} labels)` : "";
}

/** The toast after POST /views/increment-rules: `n` views updated, `decisions` to look at again. */
export function rebuiltToast(n, decisions) {
  const views = `${n} label ${n === 1 ? "view uses" : "views use"} the label field now.`;
  if (!(decisions > 0)) return views;
  return `${views} ${decisions} ${decisions === 1 ? "decision needs" : "decisions need"} a second look.`;
}

const REBUILD_MESSAGES = {
  view_changed: "These views changed meanwhile. Reload and try again.",
};

/** Words for a failed POST /views/increment-rules. */
export function describeRebuildError(err) {
  const code = err?.body?.error;
  if (code === "too_many_increments") {
    return `These views have more labels than a rule with the label field can hold${capWords(err.body.message)}.`;
  }
  return REBUILD_MESSAGES[code] || describeSetupError(err, "Couldn't update the views — please try again.");
}

/** Whether the setup page shows the "old view setup" note for this listing. */
export const legacyModeNote = (listing) => (listing && listing.mode !== "conditions" ? LEGACY_MODE_NOTE : null);
