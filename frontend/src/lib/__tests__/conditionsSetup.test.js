import { describe, it, expect } from "vitest";
import { ApiError, ConflictError, ForbiddenError } from "../api.js";
import { tagSetErrors, findingsText, settingsErrorText } from "../conditionsSetup.js";

const GOOD = {
  id: "inc",
  name: "Increment",
  word: "INC",
  values: { from: 1, to: 6 },
  misspellings: ["Increment", "NC"],
};

describe("tagSetErrors", () => {
  it("accepts a valid tag set", () => {
    expect(tagSetErrors(GOOD)).toEqual({});
    expect(tagSetErrors({ ...GOOD, misspellings: [] })).toEqual({});
  });

  it("names what to fix per part", () => {
    expect(tagSetErrors({ ...GOOD, name: "  " })).toEqual({ name: "Enter a name." });
    expect(tagSetErrors({ ...GOOD, word: "" })).toEqual({ word: "Enter the tag word, e.g. INC." });
    expect(tagSetErrors({ ...GOOD, word: "x".repeat(21) })).toEqual({ word: "Use at most 20 characters." });
    expect(tagSetErrors({ ...GOOD, values: { from: 0, to: 6 } })).toEqual({ values: "Use whole numbers from 1 to 999." });
    expect(tagSetErrors({ ...GOOD, values: { from: 1, to: 1000 } })).toEqual({ values: "Use whole numbers from 1 to 999." });
    expect(tagSetErrors({ ...GOOD, values: { from: 1.5, to: 6 } })).toEqual({ values: "Use whole numbers from 1 to 999." });
    expect(tagSetErrors({ ...GOOD, values: { from: 6, to: 1 } })).toEqual({ values: "The first value must not be above the last." });
    expect(tagSetErrors({ ...GOOD, values: undefined })).toEqual({ values: "Use whole numbers from 1 to 999." });
  });

  it("checks misspellings: not blank, not the word, no repeats (any case)", () => {
    expect(tagSetErrors({ ...GOOD, misspellings: ["NC", " "] })).toEqual({ misspellings: "Remove the empty misspelling." });
    expect(tagSetErrors({ ...GOOD, misspellings: ["inc"] })).toEqual({ misspellings: "“inc” is the tag word itself." });
    expect(tagSetErrors({ ...GOOD, misspellings: ["NC", "nc "] })).toEqual({ misspellings: "“nc” is listed twice." });
  });

  it("handles a missing draft", () => {
    expect(Object.keys(tagSetErrors(null)).sort()).toEqual(["name", "values", "word"]);
  });
});

describe("findingsText", () => {
  it("words each finding, marking misspellings", () => {
    expect(
      findingsText([
        { raw: "INC2/INC.3", values: [3, 2], kind: "misspelled" },
        { raw: "INC 4", values: [4], kind: "clean" },
      ])
    ).toEqual(["“INC2/INC.3” → 2, 3 (misspelled)", "“INC 4” → 4"]);
  });

  it("says when nothing was found", () => {
    expect(findingsText([])).toEqual(["No tags found"]);
    expect(findingsText(null)).toEqual(["No tags found"]);
  });
});

describe("settingsErrorText", () => {
  it("words the settings conflict codes", () => {
    expect(settingsErrorText(new ConflictError(null, { error: "stale_settings", version: 3, value: [] }))).toBe(
      "Someone else changed this — reload to see their version."
    );
    expect(settingsErrorText(new ConflictError(null, { error: "tag_set_in_use", name: "Increment" }))).toBe(
      "Increment is used by a view or setting and can't be removed."
    );
    expect(settingsErrorText({ error: "conditions_not_enabled" })).toBe(
      "These settings become editable when this project switches to the new filters."
    );
  });

  it("never shows an id as the tag set name", () => {
    const err = new ConflictError(null, { error: "tag_set_in_use", name: "f00dcafe-0000-4000-8000-000000000000" });
    expect(settingsErrorText(err)).toBe("This tag set is used by a view or setting and can't be removed.");
  });

  it("falls back to the setup wording for everything else", () => {
    expect(settingsErrorText(new ForbiddenError(null))).toBe("You don't have permission to do that.");
    expect(settingsErrorText(new ApiError(500, { error: "boom" }))).toBe("Something went wrong — please try again.");
  });
});

import {
  settingsEditable, settingsReadOnlyNote, scopeCondition, withScopeCondition, receivedCondition,
  withReceivedCondition, fallbackText, setupTryBody, tagSetsOf, withTagSets, newTagSet,
  assignTagSetIds, duplicateNameError, DEFAULT_RECEIVED, staleOutcome, misspellingsFromText, misspellingsToText, tagSetsProblem, parseBoxText,
} from "../conditionsSetup.js";

const COND = { v: 1, kind: "rfi", root: { all: [] } };

describe("hard gate", () => {
  it("is editable only with edit_settings and conditions mode", () => {
    expect(settingsEditable(true, "conditions")).toBe(true);
    expect(settingsEditable(true, "legacy")).toBe(false);
    expect(settingsEditable(false, "conditions")).toBe(false);
    expect(settingsEditable(true, undefined)).toBe(false);
  });
  it("words why it is read-only", () => {
    const off = settingsErrorText({ error: "conditions_not_enabled" });
    expect(settingsReadOnlyNote(true, "conditions")).toBeNull();
    expect(settingsReadOnlyNote(true, "legacy")).toBe(off);
    expect(settingsReadOnlyNote(false, "legacy")).toBe(off);
    expect(settingsReadOnlyNote(false, "conditions")).toMatch(/only a project manager/);
  });
});

describe("stored shapes", () => {
  it("reads and writes scope in either shape", () => {
    expect(scopeCondition(COND)).toBe(COND);
    expect(scopeCondition({ rfi: COND })).toBe(COND);
    expect(scopeCondition(null)).toBeNull();
    expect(withScopeCondition({ rfi: COND }, { ...COND, v: 2 })).toEqual({ rfi: { ...COND, v: 2 } });
    expect(withScopeCondition(COND, { ...COND, v: 2 }).v).toBe(2);
  });
  it("replaces only the received condition", () => {
    const doc = { v: 1, when: "first_true_in_history", condition: COND, fallback: ["openedAt"] };
    expect(receivedCondition(doc)).toBe(COND);
    expect(withReceivedCondition(doc, COND).fallback).toEqual(["openedAt"]);
    expect(withReceivedCondition(doc, { ...COND, v: 2 }).condition.v).toBe(2);
  });
  it("names fallback fields, never keys", () => {
    const schema = { fields: [{ key: "openedAt", name: "Opened date" }, { key: "createdAt", name: "Created date" }] };
    expect(fallbackText(["openedAt", "createdAt", "zzz"], schema)).toBe("Opened date, then Created date");
    expect(fallbackText(["zzz"], schema)).toBeNull();
  });
  it("builds the try body only when the editor is clean", () => {
    expect(setupTryBody("scope", COND, false)).toEqual({ kind: "rfi", target: "scope", condition: COND });
    expect(setupTryBody("scope", COND, true)).toBeNull();
    expect(setupTryBody("received", null, false)).toBeNull();
  });
});

describe("tag sets", () => {
  it("reads a list or a wrapper and writes it back the same way", () => {
    const sets = [{ id: "inc", name: "Increment", word: "INC", values: { from: 1, to: 6 }, misspellings: ["NC"] }];
    expect(tagSetsOf(sets)).toEqual(sets);
    expect(tagSetsOf({ tagSets: sets })).toEqual(sets);
    expect(tagSetsOf(null)).toEqual([]);
    expect(withTagSets(sets, [])).toEqual([]);
    expect(withTagSets({ tagSets: sets }, [])).toEqual({ tagSets: [] });
  });
  it("makes unique ids from names for new sets", () => {
    const blank = (name) => ({ ...newTagSet(), name });
    const out = assignTagSetIds([GOOD, blank("Increment"), blank("Increment"), blank("!!")]);
    expect(out.map((s) => s.id)).toEqual(["inc", "increment", "increment-2", "tags"]);
  });
  it("never reuses the id of a saved set removed in this draft", () => {
    const blank = (name) => ({ ...newTagSet(), name });
    const saved = [GOOD, { ...GOOD, id: "phase", name: "Phase" }];
    // "Phase" was removed in the draft and a new set takes its name
    const out = assignTagSetIds([GOOD, blank("Phase")], saved);
    expect(out.map((s) => s.id)).toEqual(["inc", "phase-2"]);
    expect(assignTagSetIds([blank("Phase")], null).map((s) => s.id)).toEqual(["phase"]);
  });
  it("catches duplicate names and per-set problems", () => {
    expect(duplicateNameError([GOOD, { ...GOOD, id: "x", name: " increment " }])).toBe("Two tag sets are called “increment”.");
    expect(tagSetsProblem([GOOD])).toBeNull();
    expect(tagSetsProblem([{ ...GOOD, word: "" }])).toBe("Increment: Enter the tag word, e.g. INC.");
    expect(tagSetsProblem(Array.from({ length: 21 }, (_, i) => ({ ...GOOD, name: `n${i}` })))).toBe("Use at most 20 tag sets.");
  });
  it("round-trips the misspellings box", () => {
    expect(misspellingsFromText("NC\n I NC ,, LNC\n")).toEqual(["NC", "I NC", "LNC"]);
    expect(misspellingsToText(["NC", "LNC"])).toBe("NC\nLNC");
  });
  it("words the parse box", () => {
    expect(parseBoxText("INC 3", false, null)).toEqual(["Save this tag set to try it on text."]);
    expect(parseBoxText("  ", true, null)[0]).toMatch(/Type some text/);
    expect(parseBoxText("INC 3", true, null)).toEqual([]);
    expect(parseBoxText("INC 3", true, [{ raw: "INC 3", values: [3], kind: "clean" }])).toEqual(["“INC 3” → 3"]);
  });
});

describe("stored received and scope as the backend writes them", () => {
  const STORED = JSON.parse(
    '{"v":1,"kind":"rfi","when":"first_true_in_history","condition":{"all":[{"field":"assignedTo","op":"in","values":[{"ref":"connection"}]}]},"fallback":["openedAt","createdAt"]}'
  );
  const EDITED = { v: 1, kind: "rfi", root: { all: [] } };

  it("reads a bare root condition", () => {
    expect(receivedCondition(STORED)).toEqual({ v: 1, kind: "rfi", root: STORED.condition });
    expect(receivedCondition({ ...STORED, condition: undefined })).toBeNull();
  });
  it("writes the condition back as a bare root and keeps the rest", () => {
    const out = withReceivedCondition(STORED, EDITED);
    expect(out).toEqual({ ...STORED, condition: { all: [] } });
  });
  it("starts from the default definition when nothing is stored", () => {
    expect(withReceivedCondition(null, EDITED)).toEqual({ ...DEFAULT_RECEIVED, condition: { all: [] } });
    expect(withReceivedCondition({}, EDITED).when).toBe("first_true_in_history");
  });
  it("sends the whole definition to try-it for received", () => {
    expect(setupTryBody("received", EDITED, false, STORED)).toEqual({
      kind: "rfi",
      target: "received",
      definition: { ...STORED, condition: { all: [] } },
    });
    expect(setupTryBody("received", EDITED, false, null).definition.fallback).toEqual(["openedAt", "createdAt"]);
  });
  it("reads a scope with a bare or full condition and starts from {rfi} when empty", () => {
    const bare = { all: [{ field: "status", op: "in", values: ["open"] }] };
    expect(scopeCondition({ rfi: bare })).toEqual({ v: 1, kind: "rfi", root: bare });
    expect(withScopeCondition({ rfi: bare }, EDITED)).toEqual({ rfi: { all: [] } });
    expect(withScopeCondition(null, EDITED)).toEqual({ rfi: EDITED });
    expect(scopeCondition(null)).toBeNull();
  });
});

describe("stale settings", () => {
  it("adopts the server's version and drops the draft", () => {
    const out = staleOutcome(new ApiError(409, { error: "stale_settings", version: 7, value: { x: 1 } }));
    expect(out.version).toBe(7);
    expect(out.value).toEqual({ x: 1 });
    expect(out.message).toMatch(/your edits were not saved/);
  });
  it("is null for other errors", () => {
    expect(staleOutcome(new ApiError(409, { error: "tag_set_in_use", name: "x" }))).toBeNull();
    expect(staleOutcome(null)).toBeNull();
  });
});
