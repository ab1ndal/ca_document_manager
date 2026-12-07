import { describe, it, expect } from "vitest";
import cases from "../../../../tests/data/people_label_cases.json";
import {
  UNKNOWN_PERSON,
  assignable,
  displaySuffix,
  mergePeopleMaps,
  peopleMap,
  personDisplay,
  personLabel,
  pickerOptions,
  searchKey,
  sortPeople,
  teamIds,
} from "../people.js";

describe("parity with backend/people_directory.py (tests/data/people_label_cases.json)", () => {
  for (const c of cases.labels) {
    it(`label of ${c.person.id}`, () => expect(personLabel(c.person)).toBe(c.label));
  }
  for (const c of cases.suffixes) {
    it(`suffix of ${c.status}`, () => expect(displaySuffix(c.status)).toBe(c.suffix));
  }
  for (const c of cases.searchKeys) {
    it(`search key "${c.key}"`, () => expect(searchKey(c.person)).toBe(c.key));
  }
  it("sort order", () => {
    expect(sortPeople(cases.sortOrder.people).map((p) => p.id)).toEqual(cases.sortOrder.ids);
  });
  for (const [i, c] of cases.assignable.entries()) {
    it(`assignable case ${i}`, () => expect(assignable(c.person, { allowInactive: c.allowInactive })).toBe(c.code));
  }
});

const P = (id, name, initials, extra = {}) => ({ id, kind: "staff", name, initials, status: "active", ...extra });
const PEOPLE = [
  P("aaaaaaaaaaa1", "Eleanor Siow", "ES"),
  P("aaaaaaaaaaa2", "Ana Zhou", "AZ", { status: "inactive" }),
  P("aaaaaaaaaaa3", "Jay Bell", "JB", { status: "former" }),
  P("aaaaaaaaaaa4", "Dee Ng", "DN", { status: "firm_inactive" }),
  P("aaaaaaaaaaa5", "", "", {}),
  { id: "aaaaaaaaaaa6", kind: "company", name: "HDR", initials: "HDR", company: null, status: "active" },
  { id: "aaaaaaaaaaa7", kind: "outside_person", name: "José Núñez", initials: "JN", company: "Ébano Co", status: "active" },
];

describe("labels", () => {
  it("personLabel company equals initials shows label only", () => {
    expect(personLabel({ kind: "company", name: "HDR", initials: "HDR" })).toBe("HDR");
    expect(personLabel({ kind: "company", name: "Hennebery Eddy", initials: "HBW" })).toBe("Hennebery Eddy (HBW)");
  });

  it("unknown person shows Unknown person never id", () => {
    const map = peopleMap(PEOPLE);
    expect(personDisplay("ffffffffffff", map)).toBe(UNKNOWN_PERSON);
    expect(personDisplay("ffffffffffff", undefined)).toBe(UNKNOWN_PERSON);
    expect(personDisplay("aaaaaaaaaaa2", map)).toBe("Ana Zhou (AZ) (inactive)");
    expect(personDisplay("aaaaaaaaaaa3", map)).toBe("Jay Bell (JB) (left NYA)");
  });

  it("peopleMap holds labels, initials and status only", () => {
    const map = peopleMap(PEOPLE);
    expect(map.aaaaaaaaaaa1).toEqual({ label: "Eleanor Siow (ES)", initials: "ES", status: "active" });
    expect(Object.keys(map.aaaaaaaaaaa1).sort()).toEqual(["initials", "label", "status"]);
  });

  it("teamIds reads a list or a bare string", () => {
    expect(teamIds(["a", 3, "b"])).toEqual(["a", "b"]);
    expect(teamIds("a")).toEqual(["a"]);
    expect(teamIds(null)).toEqual([]);
  });
});

describe("picker options", () => {
  it("picker hides inactive and former unless showInactive", () => {
    expect(pickerOptions(PEOPLE).map((p) => p.id)).toEqual(["aaaaaaaaaaa1", "aaaaaaaaaaa7", "aaaaaaaaaaa6"]);
    const all = pickerOptions(PEOPLE, { showInactive: true }).map((p) => p.id);
    expect(all).toEqual(["aaaaaaaaaaa1", "aaaaaaaaaaa7", "aaaaaaaaaaa6", "aaaaaaaaaaa2", "aaaaaaaaaaa4", "aaaaaaaaaaa3"]);
  });

  it("picker never offers unnamed members", () => {
    expect(pickerOptions(PEOPLE, { showInactive: true }).some((p) => p.id === "aaaaaaaaaaa5")).toBe(false);
  });

  it("search matches initials name company accent-insensitive", () => {
    expect(pickerOptions(PEOPLE, { query: "jose" }).map((p) => p.id)).toEqual(["aaaaaaaaaaa7"]);
    expect(pickerOptions(PEOPLE, { query: "NUÑ" }).map((p) => p.id)).toEqual(["aaaaaaaaaaa7"]);
    expect(pickerOptions(PEOPLE, { query: "ebano" }).map((p) => p.id)).toEqual(["aaaaaaaaaaa7"]);
    expect(pickerOptions(PEOPLE, { query: "es" }).map((p) => p.id)).toEqual(["aaaaaaaaaaa1"]);
    expect(pickerOptions(PEOPLE, { query: "hdr" }).map((p) => p.id)).toEqual(["aaaaaaaaaaa6"]);
  });
});

describe("mergePeopleMaps", () => {
  it("a later entry for the same id replaces the earlier one; unchanged keeps identity", () => {
    const a = { x: { label: "Ana Zhou (AZ)", initials: "AZ", status: "active" } };
    expect(mergePeopleMaps(a, { x: { label: "Ana Zhou (AZ)", initials: "AZ", status: "active" } })).toBe(a);
    const b = mergePeopleMaps(a, { x: { label: "Ana Z. (AZ)", initials: "AZ", status: "inactive" }, y: { label: "HDR", initials: "HDR", status: "active" } });
    expect(b.x.label).toBe("Ana Z. (AZ)");
    expect(b.x.status).toBe("inactive");
    expect(b.y.label).toBe("HDR");
    expect(a.x.label).toBe("Ana Zhou (AZ)");
    expect(mergePeopleMaps(undefined, null)).toEqual({});
  });
});
