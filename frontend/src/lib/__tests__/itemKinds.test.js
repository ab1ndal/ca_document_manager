// The document-kind words and table bits (lib/itemKinds.js, submittals plan Task 11a).
import { describe, it, expect } from "vitest";
import { ALL_KINDS, KIND_UI, countWords, isSuperseded, kindUi, normalizeKind, numberLabel, splitRevision } from "../itemKinds.js";
import { REQUIRED_COLUMN_KEYS } from "../columnsPanel.js";

describe("itemKinds", () => {
  it("lists RFIs and submittals with the plan's words", () => {
    expect(ALL_KINDS).toEqual(["rfi", "submittal"]);
    const { rfi, submittal } = KIND_UI;
    expect([rfi.noun, rfi.nounPlural, rfi.numberKey, rfi.filePrefix, rfi.findLabel, rfi.urlParam]).toEqual(["RFI", "RFIs", "customIdentifier", "RFI_Export", "Find RFI", "rfi"]);
    expect([submittal.noun, submittal.nounPlural, submittal.numberKey, submittal.filePrefix, submittal.findLabel, submittal.urlParam]).toEqual([
      "Submittal",
      "Submittals",
      "number",
      "Submittal_Export",
      "Find submittal",
      "submittal",
    ]);
    expect(submittal.noNumber).toBe("No number");
    expect(submittal.findPlaceholder).toBe("e.g. 033100-01");
    expect([rfi.downloadKey, submittal.downloadKey]).toEqual(["virtualFolderUrn", "attachmentsCount"]);
    expect(submittal.requiredColumns).toEqual(["number", "title"]);
  });

  it("keeps the RFI required columns equal to today's columns panel set", () => {
    expect(new Set(KIND_UI.rfi.requiredColumns)).toEqual(REQUIRED_COLUMN_KEYS);
  });

  it("falls back to RFIs for an unknown kind", () => {
    expect(kindUi("bogus").noun).toBe("RFI");
    for (const bad of [undefined, null, "", "RFI", "constructor", "__proto__", 3]) {
      expect(kindUi(bad)).toBe(KIND_UI.rfi);
      expect(normalizeKind(bad)).toBe("rfi");
    }
    expect(normalizeKind("submittal")).toBe("submittal");
  });

  it("counts in running text", () => {
    expect(countWords("submittal", 1)).toBe("1 submittal");
    expect(countWords("submittal", 3)).toBe("3 submittals");
    expect(countWords("submittal", 2968)).toBe("2,968 submittals");
    expect(countWords("submittal", 0)).toBe("0 submittals");
    expect(countWords("rfi", 1)).toBe("1 RFI");
    expect(countWords("rfi", 12)).toBe("12 RFIs");
    expect(countWords("bogus", null)).toBe("0 RFIs");
  });

  it("tints only neutral submittal states and has a legend line per tint colour", () => {
    const states = ["draft", "awaiting_submission", "submitted", "in_review", "reviewed", "closed", "superseded", "void", "unknown"];
    expect(Object.keys(KIND_UI.submittal.statusTint).every((s) => states.includes(s))).toBe(true);
    expect(KIND_UI.submittal.legend).toHaveLength(3);
    expect(KIND_UI.submittal.statusTint.superseded).toEqual({ background: "#f1f5f9" });
    expect(KIND_UI.submittal.legend[2].label).toBe("Superseded: an earlier revision of a submittal; its newer revision is its own row");
    expect(KIND_UI.rfi.statusTint.open).toEqual({ background: "#ecfdf5" });
  });

  it("is frozen", () => {
    expect(Object.isFrozen(KIND_UI)).toBe(true);
    expect(Object.isFrozen(KIND_UI.submittal)).toBe(true);
    expect(Object.isFrozen(KIND_UI.rfi.requiredColumns)).toBe(true);
  });
});

describe("revision rows", () => {
  const sub = KIND_UI.submittal;
  const rfi = KIND_UI.rfi;

  it("names a submittal revision row by number + rev, never by id", () => {
    expect(numberLabel({ id: "s1~2", number: "03 30 00-12", revision: 2 }, sub)).toBe("03 30 00-12 rev 2");
    expect(numberLabel({ id: "s1~0", number: null, revision: 0 }, sub)).toBe("No number rev 0");
    // an answer without a revision reads as its number
    expect(numberLabel({ number: "033100-01" }, sub)).toBe("033100-01");
    expect(numberLabel({}, sub)).toBe("");
  });

  it("leaves RFIs unchanged", () => {
    expect(numberLabel({ customIdentifier: "05887", revision: 3 }, rfi)).toBe("05887");
    expect(numberLabel({}, rfi)).toBe("");
  });

  it("an earlier revision is isCurrentRevision false only", () => {
    expect(isSuperseded({ isCurrentRevision: false })).toBe(true);
    expect(isSuperseded({ isCurrentRevision: true })).toBe(false);
    expect(isSuperseded({})).toBe(false);
  });

  it("splits a typed revision off a number", () => {
    expect(splitRevision("03 30 00-12 rev 2")).toEqual({ number: "03 30 00-12", revision: 2 });
    expect(splitRevision(" 033100-01 Rev2 ")).toEqual({ number: "033100-01", revision: 2 });
    expect(splitRevision("033100-01 revision 10")).toEqual({ number: "033100-01", revision: 10 });
    expect(splitRevision("033100-01")).toEqual({ number: "033100-01", revision: null });
    expect(splitRevision("rev 2")).toEqual({ number: "rev 2", revision: null });
    expect(splitRevision("Prevent 2")).toEqual({ number: "Prevent 2", revision: null });
    expect(splitRevision("033100-REV2")).toEqual({ number: "033100-REV2", revision: null });
  });

  it("the counts title says what is counted, by kind", () => {
    expect(sub.countsTitle).toBe("Counts are submittal revisions NYA took part in; each revision is its own row");
    expect(rfi.countsTitle).toBe("Counts are RFIs NYA took part in");
  });
});
