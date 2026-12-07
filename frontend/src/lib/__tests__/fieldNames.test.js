import { describe, expect, it } from "vitest";
import { displayFieldName, sentenceCase } from "../fieldNames.js";

describe("sentenceCase", () => {
  it.each([
    ["Ball In Court", "Ball in court"],
    ["Created At", "Created at"],
    ["Co-Reviewers", "Co-reviewers"],
    ["Answered At (V2)", "Answered at (V2)"],
    ["Received by NYA", "Received by NYA"],
    ["Due (per ACC)", "Due (per ACC)"],
    ["RFI Type", "RFI type"],
    ["RFI ID", "RFI ID"],
    ["Rfi Id", "RFI ID"],
    ["CCD #, NMA/ACD #", "CCD #, NMA/ACD #"],
    ["Virtual Folder URN", "Virtual folder URN"],
    ["MEP Coordination Zone", "MEP coordination zone"],
    ["01 - Trade Partner", "01 - Trade partner"],
    ["12 – Ball In Court", "12 – Ball in court"],
    ["Increment", "Increment"],
    ["iPad Model", "iPad model"],
    ["McKenzie Review", "McKenzie review"],
    ["trade partner", "Trade partner"],
    ["Engineer's Note", "Engineer's note"],
  ])("%s -> %s", (input, out) => {
    expect(sentenceCase(input)).toBe(out);
  });

  it("leaves non-text and blanks alone", () => {
    expect(sentenceCase("")).toBe("");
    expect(sentenceCase(null)).toBe(null);
    expect(sentenceCase(undefined)).toBe(undefined);
  });
});

describe("displayFieldName", () => {
  it("keeps a name an admin typed as typed", () => {
    expect(displayFieldName("Ball In Court", "manual")).toBe("Ball In Court");
  });

  it("sentence-cases ACC, import and built-in names", () => {
    for (const source of ["sync", "import", "builtin", undefined]) {
      expect(displayFieldName("Ball In Court", source)).toBe("Ball in court");
    }
  });
});
