// Setup page "Views" section: the starter presets (POST /views/starter) — "All RFIs" for a
// project with no shared views, "Add project views" on any project (the admin's own tag word,
// range and phase names; no default tags) — the listing summary and the "Use the Increment
// field" notice. Pure, so every word and request body is testable; no ids ever reach the text.

import { describeSetupError } from "./setup.js";

export const VIEWS_TITLE = "Views";
/** Next to a listed view with a review pile (its base filter's review rule): what that does. */
export const REVIEW_PILE_TEXT = "Doubts go to Needs review";
export const VIEWS_DESCRIPTION ="The lists people pick from in the CA log.";
export const LEGACY_MODE_NOTE = "This project still uses the old increment setup. Ask an admin to switch it.";
export const NOT_SYNCED_TEXT = "Run the first sync before creating project views.";
export const WITH_ALL_LABEL = 'Also create "All RFIs" (every RFI, in a phase or not)';
export const WITH_ALL_WARNING = "RFIs that name no phase won't be in any view.";
export const WITHOUT_FIELD_LABEL = "Create without the Increment field";
export const USE_FIELD_LABEL = "Use the Increment field";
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
    title: hasViews ? ADD_INCREMENTS_LABEL : "Project views",
    text: "One view per phase of the project, found by a tag word in RFI titles, types and the Increment field (e.g. PH 2). RFIs whose tags disagree go to a review pile.",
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
    return { message: body.message || "The Increment field isn't used to place RFIs.", action: "withoutField", actionLabel: WITHOUT_FIELD_LABEL };
  }
  if (code === "invalid_tag_set") {
    const messages = Array.isArray(body.messages) ? body.messages.filter((m) => typeof m === "string") : [];
    return { message: messages.join(" ") || "That tag set can't be used.", action: null };
  }
  if (code && STARTER_MESSAGES[code]) return { message: STARTER_MESSAGES[code], action: code === "views_exist" ? "reload" : null };
  return { message: describeSetupError(err, "Couldn't create the views — please try again."), action: null };
}

export const createdToast = (n) => `Created ${n} ${n === 1 ? "view" : "views"}.`;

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
  const text = (Array.isArray(listing?.notices) && listing.notices.find((n) => typeof n === "string" && /use the Increment field yet/.test(n)))
    || `${flagged.length} increment ${flagged.length === 1 ? "view doesn't" : "views don't"} use the Increment field yet.`;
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
  const said = Array.isArray(listing?.notices) && listing.notices.find((n) => typeof n === "string" && /more phases than/.test(n));
  return said || `${views.length} increment ${views.length === 1 ? "view has" : "views have"} more phases than a rule with the Increment field can hold: they keep placing RFIs by title and type.`;
}

/** The toast after POST /views/increment-rules: `n` views updated, `decisions` to look at again. */
export function rebuiltToast(n, decisions) {
  const views = `${n} increment ${n === 1 ? "view uses" : "views use"} the Increment field now.`;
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
    return typeof err.body.message === "string" && err.body.message ? err.body.message : "These views have more phases than a rule with the Increment field can hold.";
  }
  return REBUILD_MESSAGES[code] || describeSetupError(err, "Couldn't update the views — please try again.");
}

/** Whether the setup page shows the "old increment setup" note for this listing. */
export const legacyModeNote = (listing) => (listing && listing.mode !== "conditions" ? LEGACY_MODE_NOTE : null);
