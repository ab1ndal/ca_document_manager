// People directory helpers of lib/setup.js (people-directory Task 8) and the add form's
// initials proposal (lib/people.js).
import { describe, expect, it } from "vitest";
import { ApiError } from "../api.js";
import {
  candidateItems,
  candidatesStatus,
  describePeopleError,
  filterPeople,
  isLastPm,
  markInactiveText,
  markedInactiveToast,
  peopleFilterCounts,
  personStatusWords,
  personTag,
  validateCompanyInitials,
} from "../setup.js";
import { proposeInitials } from "../people.js";

const people = [
  { kind: "staff", name: "Eleanor Siow", initials: "ES", role: "pm", status: "active", email: "es@x.com" },
  { kind: "staff", name: "Olive Pratt", initials: "OP", role: "pm", status: "inactive", email: "op@x.com" },
  { kind: "staff", name: "Jay Bell", initials: "JB", role: "staff", status: "former", email: "jb@x.com" },
  { kind: "outside_person", name: "Ann Brown", initials: "AB", company: "Arup", status: "active" },
  { kind: "company", name: "HDR", initials: "HDR", status: "active" },
];

describe("people directory helpers", () => {
  it("isLastPm ignores inactive PMs (directory status and members projectStatus)", () => {
    expect(isLastPm(people, "es@x.com")).toBe(true);
    expect(isLastPm(people, "op@x.com")).toBe(false);
    const members = [
      { email: "a@x.com", role: "pm", projectStatus: "active" },
      { email: "b@x.com", role: "pm", projectStatus: "inactive" },
    ];
    expect(isLastPm(members, "a@x.com")).toBe(true);
  });

  it("filter counts and filters", () => {
    expect(peopleFilterCounts(people)).toEqual({ active: 3, inactive: 2, all: 5 });
    const key = (p) => p.name.toLowerCase();
    expect(filterPeople(people, "active", "", key).map((p) => p.initials)).toEqual(["ES", "AB", "HDR"]);
    expect(filterPeople(people, "inactive", "", key).map((p) => p.initials)).toEqual(["OP", "JB"]);
    expect(filterPeople(people, "all", "ann", key).map((p) => p.initials)).toEqual(["AB"]);
  });

  it("row tags and status words", () => {
    expect(people.map(personTag)).toEqual(["NYA · PM", "NYA · PM", "NYA · Staff", "Outside · Arup", "Company"]);
    expect(personTag({ kind: "outside_person", name: "X" })).toBe("Outside");
    expect(people.map(personStatusWords)).toEqual([null, "Inactive on this project", "Left NYA", null, null]);
    expect(personStatusWords({ status: "firm_inactive" })).toBe("Inactive at NYA");
  });

  it("mark-inactive words keep the initials reserved and point to the way back", () => {
    expect(markInactiveText(people[0])).toContain("Initials ES stay reserved for them.");
    expect(markedInactiveToast(people[0])).toBe(
      "Eleanor Siow marked inactive. Make them active again any time under Inactive & former."
    );
  });

  it("describePeopleError names the holder / the listed person, else the setup words", () => {
    expect(describePeopleError(new ApiError(409, { error: "initials_taken", holder: "Eric Snow (ES)" }))).toBe(
      "Reserved for Eric Snow (ES). Initials stay with one person for good."
    );
    expect(describePeopleError(new ApiError(409, { error: "person_exists", person: { label: "Ann Brown (Arup)" } }))).toBe(
      "Ann Brown (Arup) is already on this project."
    );
    expect(describePeopleError(new ApiError(409, { error: "person_inactive", person: { label: "Jay Bell" } }))).toContain(
      "was marked inactive"
    );
    expect(describePeopleError(new ApiError(409, { error: "cannot_mark_self" }))).not.toMatch(/cannot_mark_self/);
    expect(describePeopleError(new ApiError(500, null), "Fallback.")).toBe("Fallback.");
  });

  it("company initials allow 8 letters", () => {
    expect(validateCompanyInitials("hennebry")).toBeNull();
    expect(validateCompanyInitials("HENNEBERY")).toBeTruthy();
    expect(validateCompanyInitials("")).toBeTruthy();
  });

  it("candidates: grouped items and the status line", () => {
    const items = candidateItems({ kept: [{ firmPersonId: "a" }], new: [{ firmPersonId: "b" }] });
    expect(items.map((i) => [i.key, i.unreviewed || false])).toEqual([
      ["a", false],
      ["b", true],
    ]);
    expect(candidatesStatus(8, 2)).toBe("8 NYA staff, 2 new in the NYA list.");
    expect(candidatesStatus(0, 0, true)).toBe("0 NYA staff. Type more to narrow the list.");
  });

  it("proposeInitials skips taken initials; a one-word company keeps its name", () => {
    expect(proposeInitials("outside_person", "Ann Brown", [])).toBe("AB");
    expect(proposeInitials("outside_person", "Ann Brown", ["AB"])).toBe("ABR");
    expect(proposeInitials("company", "SCHUFF", [])).toBe("SCHUFF");
    expect(proposeInitials("company", "Hennebery Eddy", [])).toBe("HE");
    expect(proposeInitials("outside_person", "", [])).toBe("");
  });
});
