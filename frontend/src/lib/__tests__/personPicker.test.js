import { describe, it, expect } from "vitest";
import {
  INACTIVE_GROUP, kindWords, makeLead, markerOf, needsAllowInactive, personRefusal, pickerItems, statusTag, teamSrText,
  toggleMember, unnamedCount, unnamedFootnote,
} from "../personPicker.js";
import { classifySaveError } from "../internalEditing.js";
import { peopleMap } from "../people.js";

const P = [
  { id: "a1", kind: "staff", name: "Eleanor Siow", initials: "ES", status: "active" },
  { id: "a2", kind: "outside_person", name: "Ana Zhou", initials: "AZ", company: "Schuff", status: "active" },
  { id: "a3", kind: "staff", name: "Jay Bell", initials: "JB", status: "firm_inactive" },
  { id: "a4", kind: "staff", name: "", initials: "", status: "active" },
  { id: "a5", kind: "company", name: "HDR", initials: "HDR", status: "active" },
];

describe("person picker rules", () => {
  it("lists named people; inactive ones only with the switch, in their group", () => {
    expect(pickerItems(P).map((i) => i.key)).toEqual(["a1", "a2", "a5"]);
    const all = pickerItems(P, { showInactive: true });
    expect(all.map((i) => i.key)).toEqual(["a1", "a2", "a5", "a3"]);
    expect(all.at(-1).group).toBe(INACTIVE_GROUP);
  });

  it("searches name, initials and company", () => {
    expect(pickerItems(P, { query: "schuff" }).map((i) => i.key)).toEqual(["a2"]);
    expect(pickerItems(P, { query: "es" }).map((i) => i.key)).toEqual(["a1"]);
  });

  it("toggle adds at the end, removes, and stops at 8", () => {
    expect(toggleMember(["a1"], "a2")).toEqual({ team: ["a1", "a2"], change: "added" });
    expect(toggleMember(["a1", "a2"], "a1")).toEqual({ team: ["a2"], change: "removed" });
    const eight = Array.from({ length: 8 }, (_, i) => `x${i}`);
    expect(toggleMember(eight, "a1").change).toBe("full");
    expect(pickerItems(P, { team: eight })[0].unavailable).toBe(true);
    expect(makeLead(["a1", "a2", "a5"], "a5")).toEqual(["a5", "a1", "a2"]);
  });

  it("allowInactive only when an added person is not active", () => {
    expect(needsAllowInactive(["a3"], ["a3", "a1"], P)).toBe(false);
    expect(needsAllowInactive(null, ["a1", "a3"], P)).toBe(true);
  });

  it("words: inactive at NYA, kinds, markers, unnamed footnote", () => {
    expect(statusTag("firm_inactive")).toBe("Inactive at NYA");
    expect(statusTag("former")).toBe("Left NYA");
    expect(kindWords(P[1])).toBe("Schuff");
    expect(kindWords(P[0])).toBe("NYA");
    expect(kindWords(P[4])).toBe("Company");
    expect(markerOf("firm_inactive")).toBe("(inactive)");
    expect(markerOf("former")).toBe("(left NYA)");
    expect(unnamedCount(P)).toBe(1);
    expect(unnamedFootnote(2)).toBe("2 invited members need a name before they can be assigned - Project setup");
    expect(teamSrText(["a1", "a3"], peopleMap(P))).toBe("Team: Eleanor Siow (lead), Jay Bell (inactive)");
  });

  it("a person refusal names the person and is its own save error kind", () => {
    const err = Object.assign(new Error("x"), { status: 403, body: { error: "person_inactive", person: { label: "Jane Doe (JD)" } } });
    expect(personRefusal(err)).toBe("Jane Doe (JD) was marked inactive. Pick someone else, or ask a PM.");
    expect(classifySaveError(err, { name: "Engr", type: "person" }, { id: "r1" })).toEqual({
      kind: "person",
      toast: "Jane Doe (JD) was marked inactive. Pick someone else, or ask a PM.",
    });
    const unnamed = Object.assign(new Error("x"), { status: 400, body: { error: "person_unnamed" } });
    expect(classifySaveError(unnamed, { name: "Engr" }, { id: "r1" }).kind).toBe("person");
    expect(personRefusal(Object.assign(new Error("x"), { status: 500 }))).toBeNull();
  });
});
