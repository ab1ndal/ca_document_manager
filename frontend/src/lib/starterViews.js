// Setup page "Views" section: the two starter presets for a project with no shared views
// (POST /views/starter), the listing summary and the "Use the Increment field" notice. Pure, so
// every word and request body is testable; no ids ever reach the text.

import { describeSetupError } from "./setup.js";

export const VIEWS_TITLE = "Views";
export const VIEWS_DESCRIPTION = "The lists people pick from on the RFI page.";
export const LEGACY_MODE_NOTE = "This project still uses the old increment setup. Ask an admin to switch it.";
export const NOT_SYNCED_TEXT = "Run the first sync before creating increment views.";
export const WITH_ALL_LABEL = 'Also create "All RFIs" (every RFI, increment or not)';
export const WITH_ALL_WARNING = "RFIs that name no increment won't be in any view.";
export const WITHOUT_FIELD_LABEL = "Create without the Increment field";
export const USE_FIELD_LABEL = "Use the Increment field";
export const CREATE_LABEL = "Create this";
export const NO_VIEWS_TEXT = "No views yet.";
/** The widest increment range one review rule holds (server: presets.MAX_INCREMENT_VALUES). */
export const MAX_INCREMENTS = 6;

export const DEFAULT_FORM = Object.freeze({ tagSetId: "", word: "INC", from: "1", to: "6", withAll: true });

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
export function starterCards({ canEditSettings, tagSets = [], syncDone = false, withAll = true }) {
  if (!canEditSettings) return [];
  const sets = Array.isArray(tagSets) ? tagSets : [];
  return [
    {
      key: "all",
      title: "One list: All RFIs",
      text: "One list of every RFI NYA took part in.",
      button: CREATE_LABEL,
      disabled: false,
      disabledText: null,
    },
    {
      key: "increments",
      title: "Increment views (INC 1 to N)",
      text: "One view per increment, with a review pile for RFIs whose increment tags disagree.",
      button: CREATE_LABEL,
      disabled: !syncDone,
      disabledText: syncDone ? null : NOT_SYNCED_TEXT,
      form: sets.length ? "select" : "inline",
      tagSetOptions: sets.map((t) => ({ value: t.id, label: t.name || t.word || "Tag set" })),
      allLabel: WITH_ALL_LABEL,
      warning: withAll ? null : WITH_ALL_WARNING,
    },
  ];
}

/** The id the server gives a new tag set from its word (as `assignTagSetIds`): "INC" -> "inc". */
export function tagSetSlug(word) {
  return String(word ?? "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 30).replace(/-+$/g, "") || "tags";
}

const asInt = (value) => (/^\s*\d+\s*$/.test(String(value ?? "")) ? Number(value) : NaN);

/** Problems with the increments form before it is sent ([] = fine); the server has the last word. */
export function validateStarterForm(form, { hasTagSets = false } = {}) {
  if (hasTagSets) return form?.tagSetId ? [] : ["Pick a tag set."];
  const errors = [];
  if (!String(form?.word ?? "").trim()) errors.push("Enter the tag word, e.g. INC.");
  const from = asInt(form?.from);
  const to = asInt(form?.to);
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 1) errors.push("From and To must be whole numbers from 1.");
  else if (from > to) errors.push("From must not be more than To.");
  else if (to - from + 1 > MAX_INCREMENTS) errors.push(`Up to ${MAX_INCREMENTS} increments.`);
  return errors;
}

/**
 * The POST /views/starter body for `card` ("all" | "increments") and the increments form
 * ({tagSetId | word, from, to, withAll}). `withoutIncrementField` only after the user confirmed.
 */
export function starterRequest(card, form = {}, { withoutIncrementField = false } = {}) {
  const key = typeof card === "string" ? card : card?.key;
  if (key === "all") return { preset: "all" };
  const body = form.tagSetId
    ? { preset: "increments", tagSetId: form.tagSetId }
    : { preset: "increments", tagSet: { word: String(form.word ?? "").trim(), from: asInt(form.from), to: asInt(form.to) } };
  body.withAll = form.withAll !== false;
  if (withoutIncrementField) body.withoutIncrementField = true;
  return body;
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
  const text = (Array.isArray(listing?.notices) && listing.notices.find((n) => typeof n === "string" && n))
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
  return REBUILD_MESSAGES[code] || describeSetupError(err, "Couldn't update the views — please try again.");
}

/** Whether the setup page shows the "old increment setup" note for this listing. */
export const legacyModeNote = (listing) => (listing && listing.mode !== "conditions" ? LEGACY_MODE_NOTE : null);
