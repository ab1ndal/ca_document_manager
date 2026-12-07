// The NYA list's words and rules (people-directory Task 8b): filters, chips, bulk eligibility,
// refresh banners per state and code, CSV preview sentences, errors. Never ids in any text.
import { describe, it, expect } from "vitest";
import {
  csvChangedText, csvImportedText, csvPreviewLines, describeFirmError, duplicateNames, entraText,
  envRoleOf, filterFirmPeople, firmCounts, initialsConfirmText, isStale, leftConfirmText, onProjectsNote,
  refreshBanner, reviewBannerText, reviewChanges, sourceText, suggestionText, whenText,
} from "../firmPeople.js";

const person = (over = {}) => ({
  id: `fp${Math.random().toString(16).slice(2, 12)}`, name: "Ann Lee", nameOverride: "", initials: "AL",
  upn: "ann@nyase.com", email: "ann@nyase.com", jobTitle: "Engineer", department: "Structures",
  reviewState: "kept", firmStatus: "active", source: "entra", entraState: "enabled", linked: true,
  linkCheck: false, suggestion: null, projects: [], version: 1, ...over,
});

const LIST = [
  person({ id: "a", name: "Ann Lee" }),
  person({ id: "b", name: "Bo Ray", reviewState: "new", suggestion: { code: "no_person_name" } }),
  person({ id: "c", name: "Cy Ode", reviewState: "new" }),
  person({ id: "d", name: "Di Fox", firmStatus: "left" }),
  person({ id: "e", name: "Ed Gray", reviewState: "excluded" }),
  person({ id: "f", name: "ann lee", entraState: "disabled", initials: "" }),
  person({ id: "g", name: "Gus Hay", entraState: "missing", linkCheck: true }),
];

describe("filters and chips", () => {
  it("counts each filter and chip", () => {
    const c = firmCounts(LIST);
    expect([c.review, c.staff, c.left, c.excluded, c.all]).toEqual([2, 4, 1, 1, 7]);
    expect(c.chips).toEqual({ linkCheck: 1, disabled: 1, missing: 1, initials: 1, duplicates: 2 });
  });

  it("filters by segment, chips and search (name, initials, email, job title)", () => {
    expect(filterFirmPeople(LIST, { filter: "review" }).map((p) => p.id)).toEqual(["b", "c"]);
    expect(filterFirmPeople(LIST, { filter: "staff", chips: ["duplicates"] }).map((p) => p.id)).toEqual(["a", "f"]);
    expect(filterFirmPeople(LIST, { filter: "all", query: "GUS" }).map((p) => p.id)).toEqual(["g"]);
    expect(filterFirmPeople(LIST, { filter: "all", query: "structures" })).toHaveLength(7);
    expect(duplicateNames(LIST).size).toBe(1);
  });
});

describe("row words", () => {
  it("names Entra trouble only, and manual rows not from Entra", () => {
    expect(entraText(person())).toBe("");
    expect(entraText(person({ entraState: "disabled" }))).toBe("Account disabled");
    expect(entraText(person({ entraState: "missing" }))).toBe("Not in Entra any more");
    expect(entraText(person({ linked: false, source: "manual", entraState: "unknown" }))).toBe("Not from Entra");
  });

  it("words suggestions with the configured domain, never hard-coded", () => {
    expect(suggestionText(person({ suggestion: { code: "outside_domains" } }), ["nyase.com"])).toBe("Email outside nyase.com");
    expect(suggestionText(person({ suggestion: { code: "outside_domains" } }), [])).toBe("Email outside the NYA domains");
    expect(suggestionText(person({ suggestion: { code: "disabled" } }))).toBe("Account disabled");
  });
});

describe("bulk", () => {
  it("sends only eligible people with their versions", () => {
    const sel = [person({ id: "x", reviewState: "new", version: 4 }), person({ id: "y", reviewState: "new", projects: [{ name: "UCSF" }], name: "Eleanor Siow" }), person({ id: "z", version: 2 })];
    expect(reviewChanges(sel, "excluded")).toEqual([{ id: "x", state: "excluded", version: 4 }, { id: "z", state: "excluded", version: 2 }]);
    expect(reviewChanges(sel, "kept").map((c) => c.id)).toEqual(["x", "y"]);
    expect(onProjectsNote(sel)).toBe("1 selected person is on projects and can't be marked: Eleanor Siow.");
  });
});

describe("refresh state", () => {
  const now = new Date("2026-12-06T20:00:00Z"); // 12:00 PT
  it("source line: graph with the Pacific time, else the off sentence", () => {
    expect(sourceText("graph", { lastSuccessAt: "2026-12-06T13:02:00Z" }, now)).toBe("From Microsoft Entra · refreshed today 5:02 AM");
    expect(sourceText("graph", {}, now)).toBe("From Microsoft Entra · not refreshed yet");
    expect(sourceText("off", null, now)).toMatch(/^Microsoft Entra isn't connected\. Upload the users file/);
    expect(whenText("2026-12-05T13:02:00Z", now)).toBe("yesterday 5:02 AM");
  });

  it("one sentence per error code", () => {
    const err = (code) => refreshBanner("graph", { lastStatus: "error", lastError: code, lastSuccessAt: "2026-12-06T13:02:00Z" }, now);
    expect(err("graph_forbidden").text).toMatch(/User\.Read\.All.*up to a day.*upload the users file/);
    expect(err("graph_no_credential").text).toMatch(/Azure identity isn't set up/);
    expect(err("graph_throttled").text).toBe("Microsoft Entra didn't answer. The list is as of today 5:02 AM. The app tries again within an hour.");
    expect(err("graph_unreachable").tone).toBe("error");
    expect(err("graph_timeout").text).toMatch(/^Microsoft Entra didn't answer in time\./);
  });

  it("stale after 36 h, a warning run is a quieter note with a filter", () => {
    expect(isStale("graph", { lastSuccessAt: "2026-12-04T13:00:00Z" }, now)).toBe(true);
    expect(refreshBanner("graph", { lastStatus: "ok", lastSuccessAt: "2026-12-04T13:00:00Z" }, now).text).toMatch(/hasn't been refreshed from Microsoft Entra since/);
    expect(isStale("off", {}, now)).toBe(false);
    const warn = refreshBanner("graph", { lastStatus: "warning", lastSuccessAt: "2026-12-06T13:00:00Z", lastCounts: { linkCandidates: 2 } }, now);
    expect(warn).toMatchObject({ tone: "note", filter: "linkCheck" });
    expect(refreshBanner("graph", { lastStatus: "ok", lastSuccessAt: "2026-12-06T13:00:00Z" }, now)).toBeNull();
  });

  it("review banner counts new people", () => {
    expect(reviewBannerText(14)).toBe("14 people are new in the NYA list. Review them so PMs can add them to projects.");
    expect(reviewBannerText(0)).toBe("");
  });
});

describe("sheet words", () => {
  it("Left NYA names the projects lost and the env role to remove", () => {
    const lines = leftConfirmText(person({ name: "Eleanor Siow", linked: false, projects: [{ name: "UCSF", projectStatus: "active" }, { name: "SFO", projectStatus: "active" }] }), { envRole: "FIRM_ADMINS" });
    expect(lines[0]).toBe("Eleanor Siow will lose 2 projects: UCSF, SFO.");
    expect(lines).toContain("They can't sign in to any project. History keeps their name.");
    expect(lines.join(" ")).toMatch(/They never signed in\./);
    expect(lines.at(-1)).toBe("Also remove them from FIRM_ADMINS in the app settings.");
    expect(envRoleOf(person({ upn: "Ann@nyase.com" }), { admins: ["ann@nyase.com"] })).toBe("FIRM_ADMINS");
  });

  it("initials change confirm", () => {
    expect(initialsConfirmText(person({ name: "Eleanor Siow", initials: "ES" }), "ESI")).toBe(
      "ES stays reserved for Eleanor; ESI becomes Eleanor's initials on every project without project-only initials."
    );
  });
});

describe("errors and CSV", () => {
  it("person_on_projects names the projects", () => {
    const err = { status: 409, body: { error: "person_on_projects", person: { label: "Ann Lee (AL)", status: "active" } } };
    const list = [person({ name: "Ann Lee", projects: [{ name: "UCSF" }, { name: "SFO" }] })];
    expect(describeFirmError(err, "x", list)).toBe("Ann Lee is on 2 projects (UCSF, SFO). Mark them inactive there instead of marking them not NYA staff.");
    expect(describeFirmError({ body: { error: "stale_person" } })).toBe("Someone changed these people meanwhile; check and try again.");
    expect(describeFirmError({ body: { error: "cannot_mark_self" } })).toBe("You can't change your own status.");
    expect(describeFirmError({ body: { error: "missing_columns" } })).toMatch(/^The file has no Object ID column\./);
  });

  it("previews in sentences and says when the list changed meanwhile", () => {
    const preview = { users: 212, counts: { adds: 3, disabled: 2, back: 1, skipped: { matches_unlinked_row: 12 } }, ignoredColumns: ["Phone", "Street"], warnings: ["no_account_enabled"], skippedLines: [], adds: ["A"], disabled: [] };
    const lines = csvPreviewLines(preview);
    expect(lines[0]).toBe("212 people in the file. 3 new, 2 now disabled, 1 back in Entra.");
    expect(lines[1]).toMatch(/^2 other columns were ignored/);
    expect(lines.join(" ")).toMatch(/12 people in the file match people already in the list who haven't signed in yet/);
    expect(lines.join(" ")).toMatch(/no Account enabled column/);
    expect(csvChangedText(preview, { counts: { adds: 2 } })).toBe("The list changed since you checked the file: 2 new instead of 3.");
    expect(csvChangedText(preview, { counts: { adds: 3 } })).toBe("");
    expect(csvImportedText({ adds: 3, updates: 1 })).toBe("Imported the users file: 3 new people to review, 1 updated.");
  });
});
