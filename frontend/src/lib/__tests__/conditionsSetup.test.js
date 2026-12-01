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
