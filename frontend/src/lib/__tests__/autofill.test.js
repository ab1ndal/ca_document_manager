import { describe, it, expect } from "vitest";
import { dismissValue, filesChecklist, ruleBody, ruleValid, rulesFor, suggestionsOf, toggleFile, withSuggestions } from "../autofill.js";

describe("autofill helpers", () => {
  it("offers rules on project RFI Text / Files columns only", () => {
    expect(rulesFor({ type: "text", scope: "project" }).map((r) => r.rule)).toEqual(["detail_refs"]);
    expect(rulesFor({ type: "files", scope: "project" }).map((r) => r.rule)).toEqual(["attachments"]);
    expect(rulesFor({ type: "text", scope: "view" })).toEqual([]);
    expect(rulesFor({ type: "text", scope: "project", itemKind: "submittal" })).toEqual([]);
    expect(rulesFor({ type: "notes", scope: "project" })).toEqual([]);
  });

  it("builds and checks the rule body", () => {
    expect(ruleBody("attachments", " SSK ")).toEqual({ rule: "attachments", contains: "SSK" });
    expect(ruleValid(ruleBody("attachments", " "))).toBe(false);
    expect(ruleValid(ruleBody("detail_refs"))).toBe(true);
    expect(ruleBody("")).toBeNull();
  });

  it("lists the RFI's files then the cell's missing ones", () => {
    const chosen = [{ src: "acc", ref: "b", name: "B.pdf" }, { src: "acc", ref: "z", name: "Z.pdf" }];
    const items = filesChecklist([{ ref: "a", name: "A.pdf" }, { ref: "b", name: "B.pdf" }], chosen);
    expect(items.map((f) => [f.ref, f.checked, f.gone])).toEqual([["a", false, false], ["b", true, false], ["z", true, true]]);
    expect(filesChecklist(null, chosen, false)[1].gone).toBe(false);
    expect(toggleFile(chosen, { ref: "b" }).map((f) => f.ref)).toEqual(["z"]);
    expect(toggleFile(chosen, { ref: "a", name: "A.pdf" }).map((f) => f.ref)).toEqual(["b", "z", "a"]);
  });

  it("adds suggestions to a cell", () => {
    expect(suggestionsOf({ _suggest: { "nya:r": ["1/S1.1"] } }, "nya:r")).toEqual(["1/S1.1"]);
    expect(suggestionsOf({}, "nya:r")).toEqual([]);
    expect(withSuggestions({ type: "text" }, "6/S7.236", ["1/S1.1", "2/S2.2"])).toBe("6/S7.236; 1/S1.1; 2/S2.2");
    expect(withSuggestions({ type: "files" }, [{ ref: "a" }], [{ ref: "a" }, { ref: "b" }]).map((f) => f.ref)).toEqual(["a", "b"]);
    expect(dismissValue({ ref: "a" })).toBe("a");
    expect(dismissValue("1/S1.1")).toBe("1/S1.1");
  });
});
