import { describe, it, expect } from "vitest";
import {
  nyaRights, columnErrorText, accNameWarning, archiveText, copySources, copyNote, presetResultText,
  layoutActionText, layoutHelpText, layoutGoneText, viewHasColumnsText, upsertInternal, optionsDraft,
  optionsPayload, optionsError, nameError, canManageColumn, savedAsToast, copyCheckboxState, STALE_TEXT,
  PM_ONLY, PRIVATE_ONLY_TEXT, SCOPE_FIXED, scopeHelp, PROJECT_HELP, PERSON_COMING, NONE_OPTION, showsIn,
} from "../internalColumnsPanel.js";

const shared = { id: "v3", name: "INC 3", visibility: "shared", canEdit: true, version: 4 };
const hot = { id: "hot", key: "nya:hot", name: "Hot", type: "text", scope: "view", viewId: "v3", options: [], version: 1 };
const engr = { id: "engr", key: "nya:engr", name: "Engr", type: "text", scope: "project", viewId: null, options: [], version: 2 };
const err = (status, body) => ({ status, body });

describe("who may add NYA columns", () => {
  it("shared view the user can edit: both scopes with settings rights", () => {
    const r = nyaRights({ view: shared, canSettings: true });
    expect(r.view).toEqual({ allowed: true, reason: null });
    expect(r.project).toEqual({ allowed: true, reason: null });
    expect(r.any).toBe(true);
  });
  it("staff on a PM's shared view: nothing, and the PM line", () => {
    const r = nyaRights({ view: { ...shared, canEdit: false }, canSettings: false });
    expect(r.any).toBe(false);
    expect(r.line).toBe(PM_ONLY);
    expect(PM_ONLY).toBe("A PM can add NYA columns to this view.");
  });
  it("a private view: no view scope, with the reason; project scope only with settings rights", () => {
    const mine = { id: "p1", name: "Mine", visibility: "private", canEdit: true };
    const r = nyaRights({ view: mine, canSettings: true });
    expect(r.view).toEqual({ allowed: false, reason: "Only shared views can have their own NYA columns" });
    expect(r.project.allowed).toBe(true);
    const s = nyaRights({ view: mine, canSettings: false });
    expect(s.any).toBe(false);
    expect(s.project.reason).toBe("Needs project settings rights");
    expect(s.line).toBe(PRIVATE_ONLY_TEXT);
  });
  it("editing a column: view scope by the view's edit right, project scope by settings rights", () => {
    expect(canManageColumn(hot, { view: shared, canSettings: false })).toBe(true);
    expect(canManageColumn(hot, { view: { ...shared, canEdit: false }, canSettings: true })).toBe(false);
    expect(canManageColumn(engr, { view: shared, canSettings: false })).toBe(false);
    expect(canManageColumn(engr, { view: shared, canSettings: true })).toBe(true);
  });
});

describe("dialog words", () => {
  it("scope help and the permanence line", () => {
    expect(scopeHelp("INC 3")).toBe("Values belong to INC 3 only; other views keep their own.");
    expect(PROJECT_HELP).toBe("One value per RFI, shared by every view that shows it (e.g. Engr).");
    expect(SCOPE_FIXED).toBe("Scope can't be changed later; the type can't either, except Text to Notes.");
    expect(PERSON_COMING).toBe("Need to assign people? Use the Person type; a Text column's values can be converted to it.");
    expect(NONE_OPTION).toBe("— None —");
  });
  it("names: 1-80 characters", () => {
    expect(nameError("")).toBe("Give the column a name.");
    expect(nameError("x".repeat(81))).toBe("Keep the name to 80 characters or fewer.");
    expect(nameError(" Hot ")).toBeNull();
  });
  it("an ACC field with the same name is a warning, not an error", () => {
    const source = { catalog: { fields: [{ key: "title", name: "Title" }] } };
    expect(accNameWarning("title", source)).toBe("An ACC field is also named Title. Both can be shown; this one is marked NYA.");
    expect(accNameWarning("Hot", source)).toBeNull();
  });
  it("create refusals in words, naming the clash", () => {
    expect(columnErrorText(err(409, { error: "duplicate_name", name: "Notes" }), { scope: "view", viewName: "INC 3" })).toBe("INC 3 already has a column named Notes.");
    expect(columnErrorText(err(409, { error: "duplicate_name", name: "Notes" }), { scope: "project", viewName: "INC 3" })).toBe("This project already has a column named Notes.");
    expect(columnErrorText(err(400, { error: "type_change_not_allowed" }))).toBe("Only a Text column can change type, and only to Notes.");
    expect(columnErrorText(err(409, { error: "stale_view" }), {})).toBe(STALE_TEXT);
    expect(STALE_TEXT).toBe("This view changed since you opened the panel. Reload it to add the column.");
    expect(columnErrorText(err(409, { error: "too_many_columns" }), {})).toMatch(/200 NYA columns/);
    expect(columnErrorText(err(400, { error: "invalid_options" }), {})).toMatch(/option/);
    expect(columnErrorText(err(403, {}), {})).toMatch(/rights/);
    expect(columnErrorText(err(0, null), {})).toMatch(/try again/);
  });
  it("archive confirm, and where a project column shows", () => {
    expect(archiveText(hot)).toBe("It disappears from every view. Its values are kept, and a PM or Admin can restore it from Project setup.");
    const views = [shared, { id: "v2", name: "INC 2", visibility: "shared", columns: [{ key: "nya:engr" }] }, { ...shared, columns: [{ key: "nya:engr" }] }];
    expect(showsIn(engr, views)).toEqual(["INC 2", "INC 3"]);
    expect(showsIn(hot, views)).toEqual([]);
  });
  it("view delete / made private refused while it owns NYA columns", () => {
    expect(viewHasColumnsText(["Hot", "Notes"])).toBe("Archive this view's NYA columns first: Hot, Notes.");
  });
});

describe("options editor", () => {
  const status = { type: "choice", options: [{ id: "o1", label: "Drafting", retired: false }, { id: "o2", label: "Old", retired: true }] };
  it("drafts carry ids only for stored options and send them back unchanged", () => {
    const d = optionsDraft(status);
    expect(d.map((o) => [o.label, o.stored, o.retired])).toEqual([["Drafting", true, false], ["Old", true, true]]);
    const next = [...d, { uid: "n1", label: " In review ", stored: false, retired: false }];
    expect(optionsPayload(next)).toEqual([
      { id: "o1", label: "Drafting", retired: false },
      { id: "o2", label: "Old", retired: true },
      { label: "In review", retired: false },
    ]);
  });
  it("labels: required, 80 characters, all different", () => {
    expect(optionsError([{ label: "A" }, { label: "a " }])).toBe("Each option needs a different name.");
    expect(optionsError([{ label: "" }])).toBe("Give every option a name.");
    expect(optionsError([{ label: "x".repeat(81) }])).toBe("Keep option names to 80 characters or fewer.");
    expect(optionsError(Array.from({ length: 101 }, (_, i) => ({ label: `o${i}` })))).toBe("A column can have up to 100 options.");
    expect(optionsError([])).toBe("Add at least one option.");
    expect(optionsError([{ label: "Yes" }])).toBeNull();
  });
});

describe("copy and layouts", () => {
  const views = [shared, { id: "v2", name: "INC 2", visibility: "shared" }, { id: "p", name: "Mine", visibility: "private", mine: true }];
  const notes2 = { ...hot, id: "n2", key: "nya:n2", name: "Notes", viewId: "v2", type: "notes" };
  const hot2 = { ...hot, id: "h2", key: "nya:h2", name: "hot", viewId: "v2" };
  it("sources: other views owning live NYA columns; names already here disabled", () => {
    const out = copySources(views, [hot, engr, notes2, hot2], "v3");
    expect(out).toEqual([{ view: views[1], columns: [{ column: notes2, taken: false }, { column: hot2, taken: true }] }]);
  });
  it("notes for skipped names", () => {
    expect(copyNote([])).toBe("");
    expect(copyNote(["Notes"])).toBe("Not copied: Notes (this view already has one).");
    expect(copyNote(["Notes", "Hot"])).toBe("Not copied: Notes, Hot (this view already has them).");
    expect(presetResultText([{ name: "Hot RFIs" }, { name: "Engr" }], ["Addl Notes"])).toBe("Added Hot RFIs, Engr. Already on this view: Addl Notes.");
    expect(presetResultText([], ["Engr"])).toBe("Already on this view: Engr.");
  });
  it("layout words come from the layout", () => {
    const layout = { id: "inc3-log", name: "INC 3 log", description: "UCSF's INC 3 RFI log format" };
    expect(layoutActionText(layout)).toBe("Add the INC 3 log's columns");
    expect(layoutHelpText(layout)).toBe("Creates the columns this log uses, with its exact names, so Export for INC 3 log fills them. You can rename or change options later.");
    expect(layoutGoneText(layout)).toBe("This project no longer uses the INC 3 log format.");
  });
  it("upsertInternal merges returned columns into the source", () => {
    const src = { catalog: null, internal: [hot] };
    const renamed = { ...hot, name: "Hot RFIs", version: 2 };
    expect(upsertInternal(src, [renamed, engr]).internal).toEqual([renamed, engr]);
    expect(upsertInternal(null, [engr])).toEqual({ catalog: null, internal: [engr] });
  });
});

describe("Save as", () => {
  it("copy checkbox: on when the source owns NYA columns, the user may and the copy is shared", () => {
    const internal = [hot, engr];
    expect(copyCheckboxState({ source: shared, internal, canInternal: true, visibility: "shared" })).toEqual({ shown: true, disabled: false, reason: null });
    expect(copyCheckboxState({ source: shared, internal, canInternal: true, visibility: "private" })).toEqual({ shown: true, disabled: true, reason: "Only shared views can have their own NYA columns" });
    expect(copyCheckboxState({ source: shared, internal: [engr], canInternal: true, visibility: "shared" }).shown).toBe(false);
    expect(copyCheckboxState({ source: shared, internal, canInternal: false, visibility: "shared" }).shown).toBe(false);
  });
  it("toasts name the copied or dropped columns", () => {
    expect(savedAsToast({ name: "INC 3 copy" }, "INC 3")).toEqual([{ text: "INC 3 copy saved.", kind: "info" }]);
    expect(savedAsToast({ name: "X", copiedInternalColumns: ["Hot", "Notes"] }, "INC 3")).toEqual([
      { text: "X saved.", kind: "info" },
      { text: "Copied NYA columns (empty): Hot, Notes", kind: "info" },
    ]);
    expect(savedAsToast({ name: "X", droppedInternalColumns: ["Hot"] }, "INC 3")).toEqual([
      { text: "X saved.", kind: "info" },
      { text: "NYA columns of INC 3 stay with INC 3: Hot", kind: "warning" },
    ]);
  });
});

describe("carry-forward words", () => {
  it("names the source revision and drops zero clauses", async () => {
    const { carryButtonText, carriedText, carryUndoneText, carryErrorText } = await import("../internalColumnsPanel.js");
    expect(carryButtonText(1)).toBe("Copy empty NYA fields from rev 1");
    expect(carriedText({ copied: [{}, {}], skippedFilled: 1, skippedLocked: 0, fromRevision: 1 })).toBe(
      "Copied 2 NYA values from rev 1 (1 already filled)."
    );
    expect(carriedText({ copied: [{}], skippedFilled: 0, skippedLocked: 0, fromRevision: 0 })).toBe("Copied 1 NYA value from rev 0.");
    expect(carriedText({ copied: [], skippedFilled: 2, skippedLocked: 1, fromRevision: 3 })).toBe(
      "Nothing copied from rev 3 (2 already filled, 1 being edited by someone)."
    );
    expect(carriedText({ copied: [], skippedFilled: 0, skippedLocked: 0, fromRevision: 0 })).toBe("Rev 0 has no NYA values to copy.");
    expect(carriedText({ copied: [{}], skippedInvalid: 1, fromRevision: 2 })).toBe("Copied 1 NYA value from rev 2 (1 no longer fit the column).");
    expect(carryUndoneText({ cleared: [{}, {}], skippedChanged: 0, skippedLocked: 0 })).toBe("Copy undone: 2 NYA values cleared.");
    expect(carryUndoneText({ cleared: [{}], skippedChanged: 1, skippedLocked: 0 })).toBe("Copy undone: 1 NYA value cleared (1 changed since, kept).");
    expect(carryUndoneText({ cleared: [], skippedChanged: 2 })).toBe("Nothing cleared (2 changed since, kept).");
    expect(carryErrorText({ body: { error: "no_previous_revision" } })).toMatch(/^No earlier revision/);
    expect(carryErrorText({ body: { error: "not_in_view" } })).toBe("This submittal revision is no longer in this view.");
    expect(carryErrorText({ status: 500 })).toBe("Couldn't copy the NYA fields. Try again.");
    expect(carryErrorText({ status: 500 }, { undo: true })).toBe("Couldn't undo the copy. Try again.");
  });
});
