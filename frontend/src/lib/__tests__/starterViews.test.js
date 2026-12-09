import { describe, it, expect } from "vitest";
import {
  DEFAULT_FORM,
  LEGACY_MODE_NOTE,
  NOT_SYNCED_TEXT,
  USE_FIELD_LABEL,
  WITH_ALL_WARNING,
  WITHOUT_FIELD_LABEL,
  createdToast,
  describeRebuildError,
  describeStarterError,
  firstSyncDone,
  incrementRulesNotice,
  starterNotices,
  NO_LABEL_FIELD_TEXT,
  legacyModeNote,
  rebuiltToast,
  retryOnSavedTagSet,
  startingTagSet,
  tooManyPhasesNotice,
  sharedViewRows,
  starterCards,
  starterRequest,
  tagSetSlug,
  validateStarterForm,
  phaseValues,
} from "../starterViews.js";
import { emptyViewsText, showEmptyViews } from "../emptyViews.js";
import { initialEditSheet, withoutEditParam } from "../editLink.js";

const err = (body, status = 409) => ({ status, body });
const ID = /[0-9a-f]{8}-[0-9a-f]{4}-/i;

describe("starterCards", () => {
  it("starterCards shows no cards without edit_settings", () => {
    expect(starterCards({ canEditSettings: false, syncDone: true })).toEqual([]);
  });

  it("offers All RFIs and label views with their words", () => {
    const [all, inc] = starterCards({ canEditSettings: true, syncDone: true });
    expect([all.title, all.text, all.button]).toEqual(["One list: All RFIs", "One list of every RFI NYA took part in.", "Create this"]);
    expect(inc.title).toBe("One view per label");
    expect(inc.text).not.toMatch(/\bINC\b/); // INC is one project's word, not a default
    expect(inc.allLabel).toBe('Also create "All RFIs" (every RFI, labelled or not)');
    expect(inc.form).toBe("inline");
    const withSets = starterCards({ canEditSettings: true, syncDone: true, tagSets: [{ id: "phase", name: "Phase" }] })[1];
    expect(withSets.form).toBe("select");
    expect(withSets.tagSetOptions).toEqual([{ value: "phase", label: "Phase" }, { value: "", label: "A new tag word…" }]);
  });

  it("a project with views is offered only Add project views, and no second All RFIs", () => {
    const cards = starterCards({ canEditSettings: true, syncDone: true, hasViews: true, hasAllView: true, withAll: false });
    expect(cards.map((c) => [c.key, c.title, c.button])).toEqual([["increments", "One view per label", "Add project views"]]);
    expect([cards[0].allLabel, cards[0].warning]).toEqual([null, null]);
    const noAll = starterCards({ canEditSettings: true, syncDone: true, hasViews: true, hasAllView: false })[0];
    expect(noAll.allLabel).toBe('Also create "All RFIs" (every RFI, labelled or not)');
  });

  it("starterCards disables the increments card until the first sync", () => {
    const [all, inc] = starterCards({ canEditSettings: true, syncDone: false });
    expect(all.disabled).toBe(false);
    expect([inc.disabled, inc.disabledText]).toEqual([true, NOT_SYNCED_TEXT]);
    expect(NOT_SYNCED_TEXT).toBe("Run the first sync before creating project views.");
    expect(firstSyncDone({ sync: { lastFullSuccessAt: "2026-12-01T00:00:00Z" } })).toBe(true);
    expect(firstSyncDone({ sync: {} })).toBe(false);
  });

  it("starterCards shows the no-increment warning only when All RFIs is unchecked", () => {
    expect(starterCards({ canEditSettings: true, syncDone: true, withAll: true })[1].warning).toBe(null);
    expect(starterCards({ canEditSettings: true, syncDone: true, withAll: false })[1].warning).toBe(WITH_ALL_WARNING);
    expect(WITH_ALL_WARNING).toBe("RFIs that carry no label won't be in any view.");
  });
});

describe("starterRequest", () => {
  it("builds the All RFIs body", () => {
    expect(starterRequest("all", DEFAULT_FORM)).toEqual({ preset: "all" });
  });

  it("starterRequest builds tagSet body when none saved", () => {
    expect(starterRequest("increments", { word: " Phase ", from: "1", to: "4", withAll: true })).toEqual({
      preset: "increments", tagSet: { word: "Phase", from: 1, to: 4 }, withAll: true,
    });
  });

  it("starterRequest uses tagSetId when one saved", () => {
    expect(starterRequest({ key: "increments" }, { tagSetId: "inc", word: "x", withAll: true })).toEqual({
      preset: "increments", tagSetId: "inc", withAll: true,
    });
  });

  it("has no default tag word or range", () => {
    expect([DEFAULT_FORM.word, DEFAULT_FORM.to]).toEqual(["", ""]);
  });

  it("sends the phase names only when one was typed; blanks keep the tag", () => {
    const form = { word: "PH", from: "1", to: "3", names: ["", "Structure"] };
    expect(starterRequest("increments", form).names).toEqual(["PH 1", "Structure", "PH 3"]);
    expect("names" in starterRequest("increments", { ...form, names: [" "] })).toBe(false);
    const saved = [{ id: "zone", word: "Zone", values: { from: 2, to: 3 } }];
    expect(starterRequest("increments", { tagSetId: "zone", names: ["East"] }, { tagSets: saved }).names).toEqual(["East", "Zone 3"]);
    expect(phaseValues({ tagSetId: "zone" }, saved)).toEqual([2, 3]);
    expect(phaseValues({ word: "PH", from: "1", to: "40" })).toEqual([]); // too many to name: the server says
  });

  it("never asks for a second All RFIs when the project has one", () => {
    expect(starterRequest("increments", { word: "PH", from: "1", to: "2", withAll: true }, { hasAllView: true }).withAll).toBe(false);
  });

  it("starterRequest sends withAll true by default and false only when unchecked", () => {
    expect(starterRequest("increments", { word: "INC", from: "1", to: "6" }).withAll).toBe(true);
    expect(starterRequest("increments", { ...DEFAULT_FORM, withAll: false }).withAll).toBe(false);
  });

  it("starterRequest adds withoutIncrementField only after the confirm", () => {
    expect("withoutIncrementField" in starterRequest("increments", DEFAULT_FORM)).toBe(false);
    expect(starterRequest("increments", DEFAULT_FORM, { withoutIncrementField: true }).withoutIncrementField).toBe(true);
  });

  it("derives the tag set id from the word", () => {
    expect([tagSetSlug("INC"), tagSetSlug(" Work Package "), tagSetSlug("!!")]).toEqual(["inc", "work-package", "tags"]);
  });

  it("checks the inline form", () => {
    expect(validateStarterForm({ word: "PH", from: "1", to: "6" })).toEqual([]);
    expect(validateStarterForm({ word: " ", from: "1", to: "2" })).toEqual(["Enter the tag word your team writes in RFI titles, e.g. PH."]);
    expect(validateStarterForm({ word: "INC", from: "4", to: "2" })).toEqual(["From must not be more than To."]);
    expect(validateStarterForm({ word: "INC", from: "1", to: "10" })).toEqual([]); // no cap here: the rule size decides
    expect(validateStarterForm(DEFAULT_FORM)).toHaveLength(2); // nothing typed yet
    expect(validateStarterForm({ tagSetId: "phase" }, { hasTagSets: true })).toEqual([]);
    expect(validateStarterForm({ word: "INC", from: "a", to: "2" })).toHaveLength(1);
    expect(validateStarterForm({ tagSetId: "" }, { hasTagSets: true })).toHaveLength(2); // "a new tag word": the inline checks
  });
});

describe("describeStarterError", () => {
  it("describeStarterError maps every code", () => {
    expect(describeStarterError(err({ error: "views_exist" }))).toEqual({ message: "Views were just created by someone else.", action: "reload" });
    expect(describeStarterError(err({ error: "view_id_used" })).message).toBe("Couldn't create the views. Try again.");
    expect(describeStarterError(err({ error: "conditions_not_enabled" })).message).toBe(LEGACY_MODE_NOTE);
    expect(describeStarterError(err({ error: "sync_running" })).message).toBe("A sync is running — try again in a minute.");
    expect(describeStarterError(err({ error: "tag_set_exists" })).message).toMatch(/already exists/);
    expect(describeStarterError(err({ error: "invalid_tag_set", messages: ["Up to 6 increments."] }, 422)).message).toBe("Up to 6 labels.");
    expect(describeStarterError({ status: 0 }).message).toBe("Can't reach the server.");
    expect(describeStarterError(new Error("x")).message).toBe("Couldn't create the views — please try again.");
  });

  it("describeStarterError maps not_synced and increment_field_missing", () => {
    expect(describeStarterError(err({ error: "not_synced" })).message).toBe(NOT_SYNCED_TEXT);
    const msg = 'The Increment field isn\'t used to place RFIs: no field named "Increment" in this project';
    expect(describeStarterError(err({ error: "increment_field_missing", message: msg }))).toEqual({
      message: NO_LABEL_FIELD_TEXT, action: "withoutField", actionLabel: WITHOUT_FIELD_LABEL,
    });
    expect(NO_LABEL_FIELD_TEXT).toMatch(/^No label field found\./);
    expect(WITHOUT_FIELD_LABEL).toBe("Create without a label field");
    // the success notice with the same server words reads the same
    expect(starterNotices({ notices: [msg, msg, "Other note", 3] })).toEqual([NO_LABEL_FIELD_TEXT, "Other note"]);
    expect(starterNotices(null)).toEqual([]);
  });
});

describe("listing helpers", () => {
  const listing = {
    mode: "conditions",
    notices: ["2 increment views don't use the Increment field yet."],
    views: [
      { id: "all-rfis-a1b2c3", name: "All RFIs", visibility: "shared", position: 2, version: 1, hasReview: false },
      { id: "inc-1-a1b2c3", name: "INC 1", visibility: "shared", position: 0, version: 3, hasReview: true, rulesWithoutIncrementField: true },
      { id: "inc-2-a1b2c3", name: "INC 2", visibility: "shared", position: 1, version: 1, hasReview: true, rulesWithoutIncrementField: true },
      { id: "mine-a1b2c3", name: "Mine", visibility: "private", position: 0, version: 1 },
    ],
  };

  it("lists the shared views by position", () => {
    expect(sharedViewRows(listing).map((v) => [v.name, v.hasReview])).toEqual([["INC 1", true], ["INC 2", true], ["All RFIs", false]]);
  });

  it("incrementRulesNotice shows the rebuild button only with edit_settings", () => {
    const n = incrementRulesNotice(listing, true);
    expect(n.text).toBe("2 label views don't use the label field yet.");
    expect(n.views).toEqual([{ id: "inc-1-a1b2c3", version: 3 }, { id: "inc-2-a1b2c3", version: 1 }]);
    expect(n.button).toBe(USE_FIELD_LABEL);
    expect(n.recheck).toBe(null); // no decisions in these views
    expect(incrementRulesNotice(listing, false).button).toBe(null);
    expect(incrementRulesNotice({ views: [] }, true)).toBe(null);
  });

  it("incrementRulesNotice says how many decisions need a second look", () => {
    const withDecisions = {
      ...listing,
      views: listing.views.map((v) => (v.rulesWithoutIncrementField ? { ...v, decisionsToRecheck: v.name === "INC 1" ? 2 : 1 } : v)),
    };
    expect(incrementRulesNotice(withDecisions, true).recheck).toBe(
      "The rules change, so 3 Accept/Reject decisions in these views will need a second look."
    );
    const one = { ...listing, views: listing.views.map((v) => (v.name === "INC 1" ? { ...v, decisionsToRecheck: 1 } : v)) };
    expect(incrementRulesNotice(one, true).recheck).toBe(
      "The rules change, so 1 Accept/Reject decision in these views will need a second look."
    );
    expect(incrementRulesNotice(withDecisions, false).recheck).toBe(null);
  });

  it("tooManyPhasesNotice lists views too wide for the Increment field, apart from the upgrade", () => {
    const wide = {
      views: [
        { id: "ph-1-a1b2c3", name: "Foundations", visibility: "shared", position: 0, version: 1, incrementFieldTooMany: true },
        { id: "z-1-a1b2c3", name: "Zone 1", visibility: "shared", position: 1, version: 1, rulesWithoutIncrementField: true },
      ],
      notices: [
        "1 increment view doesn't use the Increment field yet.",
        "1 increment view has more phases than a rule with the Increment field can hold (up to 6): they keep placing RFIs by title and type.",
      ],
    };
    expect(tooManyPhasesNotice(wide)).toBe(
      "1 label view has more labels than a rule with the label field can hold (up to 6 labels): they keep finding the label in titles and types.",
    );
    expect(incrementRulesNotice(wide, true).text).toBe("1 label view doesn't use the label field yet.");
    expect(incrementRulesNotice(wide, true).views).toEqual([{ id: "z-1-a1b2c3", version: 1 }]);
    expect(tooManyPhasesNotice({ views: wide.views })).toMatch(/^1 label view has more labels than a rule with the label field can hold: /);
    expect(tooManyPhasesNotice(listing)).toBe(null);
  });

  it("the tag_set_exists retry uses the saved set only when it holds the typed phases", () => {
    const body = { preset: "increments", tagSet: { word: "PH", from: 1, to: 3 }, names: ["A", "B", "C"], withAll: false };
    expect(retryOnSavedTagSet(body, { id: "ph", values: { from: 1, to: 3 } })).toEqual({ preset: "increments", tagSetId: "ph", names: ["A", "B", "C"], withAll: false });
    expect(retryOnSavedTagSet(body, { id: "ph", values: { from: 1, to: 5 } })).toBe(null); // names would move
    expect(retryOnSavedTagSet(body, null)).toBe(null);
  });

  it("startingTagSet: first saved set without views, a new word with views, never switched away", () => {
    const sets = [{ id: "inc" }, { id: "ph" }];
    const blank = { ...DEFAULT_FORM };
    expect(startingTagSet(blank, sets, { hasViews: false, initial: true }).tagSetId).toBe("inc");
    expect(startingTagSet(blank, sets, { hasViews: true, initial: true }).tagSetId).toBe("");
    expect(startingTagSet(blank, sets, { hasViews: false })).toBe(blank); // a re-read keeps "new"
    expect(startingTagSet({ ...blank, word: "PH" }, sets, { initial: true }).tagSetId).toBe("");
    expect(startingTagSet({ ...blank, tagSetId: "gone", names: ["x"] }, sets, { hasViews: true })).toEqual({ ...blank, tagSetId: "", names: [] });
    expect(startingTagSet({ ...blank, tagSetId: "ph" }, sets, { initial: true }).tagSetId).toBe("ph");
  });

  it("rebuiltToast names the updated views and the decisions to look at again", () => {
    expect(rebuiltToast(6, 0)).toBe("6 label views use the label field now.");
    expect(rebuiltToast(1, 1)).toBe("1 label view uses the label field now. 1 decision needs a second look.");
    expect(rebuiltToast(6, 4)).toBe("6 label views use the label field now. 4 decisions need a second look.");
  });

  it("says when the project still uses the old setup", () => {
    expect(legacyModeNote({ mode: "legacy", views: [] })).toBe(LEGACY_MODE_NOTE);
    expect(legacyModeNote(listing)).toBe(null);
    expect(legacyModeNote(null)).toBe(null);
  });

  it("counts created views and maps rebuild errors", () => {
    expect(createdToast(7)).toBe("Created 7 views.");
    expect(createdToast(1)).toBe("Created 1 view.");
    expect(describeRebuildError(err({ error: "view_changed" }))).toMatch(/changed meanwhile/);
    const msg = "7 increment views have more phases than a rule with the Increment field can hold (up to 6): they keep placing RFIs by title and type.";
    expect(describeRebuildError(err({ error: "too_many_increments", message: msg }))).toBe(
      "These views have more labels than a rule with the label field can hold (up to 6 labels).",
    );
    expect(describeRebuildError(err({ error: "too_many_increments" }))).toBe("These views have more labels than a rule with the label field can hold.");
  });

  it("never shows an id", () => {
    const words = JSON.stringify([starterCards({ canEditSettings: true, syncDone: true }), incrementRulesNotice(listing, true).text, sharedViewRows(listing).map((v) => v.name)]);
    expect(words).not.toMatch(ID);
  });
});

describe("emptyViews", () => {
  it("emptyViews shows the setup button only with manage_members", () => {
    expect(emptyViewsText({ canManageMembers: true })).toEqual({ title: "No views yet", body: "Create the first views in Project setup.", button: "Open project setup" });
    expect(emptyViewsText({ canManageMembers: false })).toEqual({ title: "No views yet", body: "A PM or admin sets up this project's views.", button: null });
  });

  it("emptyViewsText for editors and viewers", () => {
    expect(showEmptyViews({ fresh: true, listing: { views: [] } })).toBe(true);
    expect(showEmptyViews({ fresh: false, listing: { views: [] } })).toBe(false);
    expect(showEmptyViews({ fresh: true, listing: null })).toBe(false);
    expect(showEmptyViews({ fresh: true, listing: { views: [{ id: "a" }] } })).toBe(false);
  });
});

describe("editLink", () => {
  it("initialEditSheet from ?edit=views opens views with edit_rules", () => {
    expect(initialEditSheet({ search: "?project=p1&edit=views", canEditRules: true })).toBe("views");
    expect(initialEditSheet({ search: "", initialEdit: "views", canEditRules: true })).toBe("views");
  });

  it("initialEditSheet ignores edit=views without edit_rules", () => {
    expect(initialEditSheet({ search: "?edit=views", canEditRules: false })).toBe(null);
  });

  it("initialEditSheet ignores other values", () => {
    expect(initialEditSheet({ search: "?edit=columns", canEditRules: true })).toBe(null);
    expect(initialEditSheet({ search: "?edit=", initialEdit: "rules", canEditRules: true })).toBe(null);
  });

  it("withoutEditParam removes only edit", () => {
    expect(withoutEditParam("/app?project=p1&edit=views&view=inc-3#top")).toBe("/app?project=p1&view=inc-3#top");
    expect(withoutEditParam("/?edit=views")).toBe("/");
    expect(withoutEditParam("/?project=p1")).toBe("/?project=p1");
  });
});
