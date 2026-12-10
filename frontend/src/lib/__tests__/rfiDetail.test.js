import { describe, it, expect } from "vitest";
import {
  attachmentSummary,
  changeText,
  collapse,
  commentsNote,
  daysOpen,
  detailRows,
  dueState,
  findPlacement,
  historyRows,
  reviewState,
  neighbors,
  peopleRows,
  rfiDetailPath,
  sortResponses,
  involvementText,
} from "../rfiDetail.js";

// 2026-12-01 10:00 PT
const NOW = new Date("2026-12-01T18:00:00Z");
const PEOPLE = { U1: "Ann Lee", U2: "Bo Chen" };

describe("rfiDetailPath", () => {
  it("is project-relative and encoded", () => {
    expect(rfiDetailPath("a/b c")).toBe("/rfis/a%2Fb%20c");
  });
});

describe("daysOpen", () => {
  it("counts whole days from openedAt (else createdAt) to now", () => {
    expect(daysOpen({ status: "open", createdAt: "2026-11-21T18:00:00Z" }, NOW)).toBe(10);
    expect(daysOpen({ status: "open", openedAt: "2026-11-28T17:00:00Z", createdAt: "2026-11-01T00:00:00Z" }, NOW)).toBe(3);
  });
  it("stops at closedAt for closed / void RFIs", () => {
    expect(daysOpen({ status: "closed", createdAt: "2026-11-01T18:00:00Z", closedAt: "2026-11-05T18:00:00Z" }, NOW)).toBe(4);
    expect(daysOpen({ status: "void", createdAt: "2026-11-01T18:00:00Z" }, NOW)).toBeNull();
  });
  it("null without a start date, never negative", () => {
    expect(daysOpen({ status: "open" }, NOW)).toBeNull();
    expect(daysOpen({ status: "open", createdAt: "2026-12-02T00:00:00Z" }, NOW)).toBe(0);
  });
});

describe("dueState", () => {
  it("overdue only while pending, by PT calendar day", () => {
    expect(dueState({ status: "open", dueDate: "2026-11-28" }, NOW)).toEqual({ kind: "overdue", days: 3, text: "Overdue by 3 days" });
    expect(dueState({ status: "openRev1", dueDate: "2026-11-30T00:00:00.000Z" }, NOW)).toEqual({ kind: "overdue", days: 1, text: "Overdue by 1 day" });
    expect(dueState({ status: "answered", dueDate: "2026-11-28" }, NOW)).toBeNull();
    expect(dueState({ status: "closed", dueDate: "2026-11-28" }, NOW)).toBeNull();
  });
  it("due today / due soon", () => {
    expect(dueState({ status: "submitted", dueDate: "2026-12-01" }, NOW).text).toBe("Due today");
    expect(dueState({ status: "open", dueDate: "2026-12-04" }, NOW)).toEqual({ kind: "upcoming", days: 3, text: "Due in 3 days" });
  });
  it("uses the PT day, not the UTC day", () => {
    const lateEvening = new Date("2026-12-02T06:30:00Z"); // 12/01 22:30 PT
    expect(dueState({ status: "open", dueDate: "2026-12-01" }, lateEvening).text).toBe("Due today");
  });
  it("no due date -> null", () => {
    expect(dueState({ status: "open", dueDate: null }, NOW)).toBeNull();
    expect(dueState({ status: "open", dueDate: "garbage" }, NOW)).toBeNull();
  });
});

describe("peopleRows", () => {
  it("names only, in a fixed order, empty roles hidden", () => {
    const rfi = {
      assignedTo: [{ id: "U1", type: "user" }, { id: "R1", type: "role" }],
      managerId: "U2",
      watchers: [],
      createdBy: "UX",
      reviewers: null,
    };
    expect(peopleRows(rfi, PEOPLE)).toEqual([
      { label: "Assigned to", value: "Ann Lee, Role" },
      { label: "Manager", value: "Bo Chen" },
      { label: "Created by", value: "Unknown user" },
    ]);
  });
  it("never shows an id", () => {
    const text = JSON.stringify(peopleRows({ answeredBy: "SECRETID123" }, {}));
    expect(text).not.toContain("SECRETID123");
  });
  it("an earlier round blanks the current-round-only roles, keeps the rest", () => {
    const rfi = { assignedTo: [{ id: "U1", type: "user" }], managerId: "U2", answeredBy: "U1" };
    expect(peopleRows(rfi, PEOPLE, { earlierRound: true })).toEqual([
      { label: "Assigned to", value: null, earlierRound: true },
      { label: "Manager", value: "Bo Chen" },
      { label: "Co-reviewers", value: null, earlierRound: true },
      { label: "Answered by", value: null, earlierRound: true },
    ]);
  });
});

describe("detailRows", () => {
  it("type name, workflow fields and labelled custom fields; empties hidden", () => {
    const detail = {
      typeName: "INC 3 - Structural RFI",
      rfi: {
        priority: "high",
        discipline: ["Structural", "Civil"],
        category: [],
        costImpact: "",
        scheduleImpact: "Yes",
        locations: ["Level 1 › Area A"],
        rfiTypeId: "should-not-show",
      },
      customFields: [{ label: "Increment", value: "INC 3" }],
    };
    expect(detailRows(detail)).toEqual([
      { label: "Type", value: "INC 3 - Structural RFI" },
      { label: "Priority", value: "High" },
      { label: "Discipline", value: "Structural, Civil" },
      { label: "Schedule impact", value: "Yes" },
      { label: "Locations", value: "Level 1 › Area A" },
      { label: "Increment", value: "INC 3" },
    ]);
  });
  it("impact and priority enums read as words, never raw codes", () => {
    const rows = detailRows({
      rfi: { priority: "veryHigh", costImpact: "tbd", scheduleImpact: "notApplicable", reference: "SK-12" },
      customFields: [],
    });
    expect(rows).toEqual([
      { label: "Priority", value: "Very high" },
      { label: "Cost impact", value: "TBD" },
      { label: "Schedule impact", value: "Not applicable" },
      { label: "Reference", value: "SK-12" },
    ]);
    const words = detailRows({ rfi: { costImpact: "yes", scheduleImpact: "unknown_impact" }, customFields: [] });
    expect(words.map((r) => r.value)).toEqual(["Yes", "Unknown impact"]);
  });
  it("unknown type is neutral text, never the id", () => {
    expect(detailRows({ typeName: null, rfi: { rfiTypeId: "abc" }, customFields: [] })).toEqual([]);
  });
});

describe("historyRows", () => {
  it("stored dates in time order", () => {
    const rfi = {
      createdAt: "2026-11-01T10:00:00Z",
      answeredAt: "2026-11-05T10:00:00Z",
      updatedAt: "2026-11-06T10:00:00Z",
      closedAt: null,
    };
    expect(historyRows(rfi, "2026-11-02T10:00:00Z")).toEqual([
      { label: "Created", at: "2026-11-01T10:00:00Z" },
      { label: "Received by NYA", at: "2026-11-02T10:00:00Z" },
      { label: "Answered", at: "2026-11-05T10:00:00Z" },
      { label: "Last updated", at: "2026-11-06T10:00:00Z" },
    ]);
  });
});

describe("sortResponses", () => {
  it("newest first (updatedAt, else createdAt), input untouched", () => {
    const list = [
      { id: "a", createdAt: "2026-11-01T00:00:00Z" },
      { id: "b", createdAt: "2026-11-01T00:00:00Z", updatedAt: "2026-11-09T00:00:00Z" },
      { id: "c", createdAt: "2026-11-05T00:00:00Z" },
    ];
    expect(sortResponses(list).map((r) => r.id)).toEqual(["b", "c", "a"]);
    expect(list[0].id).toBe("a");
    expect(sortResponses(null)).toEqual([]);
  });
});

describe("attachmentSummary", () => {
  it("names when synced, a note when not yet", () => {
    expect(attachmentSummary({ attachmentsCount: 2 }, ["a.pdf", "b.pdf"])).toEqual({ count: 2, names: ["a.pdf", "b.pdf"], note: "" });
    expect(attachmentSummary({ attachmentsCount: 3 }, null)).toEqual({ count: 3, names: [], note: "File names not synced yet." });
    expect(attachmentSummary({ attachmentsCount: 0 }, null)).toEqual({ count: 0, names: [], note: "" });
    expect(attachmentSummary({}, ["x.pdf"]).count).toBe(1);
  });
});

describe("commentsNote", () => {
  it("says comments wait for a sync, or that there are none", () => {
    expect(commentsNote({ commentsCount: 3 }, null)).toBe("3 comments in ACC — they appear here after the next sync.");
    expect(commentsNote({ commentsCount: 1 }, null)).toBe("1 comment in ACC — it appears here after the next sync.");
    expect(commentsNote({ commentsCount: 0 }, null)).toBe("No comments.");
    expect(commentsNote({}, null)).toBe("No comments synced yet.");
    expect(commentsNote({ commentsCount: 2 }, [])).toBe("No comments.");
    expect(commentsNote({}, [{ text: "x" }])).toBe("");
  });
});

describe("changeText", () => {
  it("words a change by kind, never showing raw codes", () => {
    expect(changeText({ field: "Status", kind: "status", from: "open", to: "answeredRev1" })).toBe("Status: Open → Answered (Rev. 1)");
    expect(changeText({ field: "Due date", kind: "date", from: null, to: "2026-02-01T00:00:00.000Z" })).toBe("Due date set to 02/01/2026");
    expect(changeText({ field: "Assigned to", kind: "text", from: "Ann", to: null })).toBe("Assigned to cleared (was Ann)");
    expect(changeText({ field: "Closed", kind: "datetime", from: null, to: "2026-02-01T20:30:00Z" })).toBe("Closed set to 02/01/2026 12:30 PM PT");
    expect(changeText({ field: "Title", kind: "text", from: "A", to: "B" })).toBe("Title: A → B");
    expect(changeText({ field: "Cost impact", kind: "enum", from: "tbd", to: "yes" })).toBe("Cost impact: TBD → Yes");
    expect(changeText({ field: "Priority", kind: "enum", from: null, to: "veryHigh" })).toBe("Priority set to Very high");
    expect(changeText(null)).toBe("");
  });
});

describe("collapse", () => {
  it("shows the newest few until expanded", () => {
    const list = [1, 2, 3, 4, 5, 6, 7];
    expect(collapse(list, false, 5)).toEqual({ shown: [1, 2, 3, 4, 5], hidden: 2 });
    expect(collapse(list, true, 5)).toEqual({ shown: list, hidden: 0 });
    // one extra item is shown rather than hidden behind a button
    expect(collapse([1, 2, 3, 4, 5, 6], false, 5)).toEqual({ shown: [1, 2, 3, 4, 5, 6], hidden: 0 });
    expect(collapse(null, false, 5)).toEqual({ shown: [], hidden: 0 });
  });
});

describe("findPlacement", () => {
  const data = {
    items: [{ id: "i1", decision: null }, { id: "i2", decision: "accepted" }],
    review: [{ id: "r1" }],
    rejected: [{ id: "x1", decision: "rejected" }],
  };
  it("current row and bucket from the loaded view", () => {
    expect(findPlacement(data, "r1")).toEqual({ bucket: "review", row: data.review[0] });
    expect(findPlacement(data, "x1").bucket).toBe("rejected");
    expect(findPlacement(data, "i2").row).toBe(data.items[1]);
    expect(findPlacement(data, "nope")).toBeNull();
    expect(findPlacement(null, "r1")).toBeNull();
  });
});

describe("reviewState", () => {
  it("needs review: why in plain words, Accept and Reject", () => {
    const s = reviewState({ bucket: "review", row: { reason: "dropdown = INC 3; title disagrees", matchedBy: "type, title~INC3x", decisionStale: false } });
    expect(s).toEqual({
      placement: "Needs review",
      reason: "Label field: INC 3; Title disagrees",
      matchedBy: "RFI type, Title (near match: INC3x)",
      stale: false,
      actions: ["accepted", "rejected"],
    });
  });
  it("a stale decision returns to review with both choices", () => {
    const s = reviewState({ bucket: "review", row: { decision: "accepted", decisionStale: true, reason: "type = INC 3; signals changed" } });
    expect(s.stale).toBe(true);
    expect(s.actions).toEqual(["accepted", "rejected"]);
  });
  it("accepted / rejected can be undone; automatic inclusion has no action", () => {
    expect(reviewState({ bucket: "items", row: { decision: "accepted", reason: "" } })).toMatchObject({ placement: "Accepted into this view", actions: ["undo"] });
    expect(reviewState({ bucket: "rejected", row: { decision: "rejected" } })).toMatchObject({ placement: "Rejected from this view", actions: ["undo"] });
    expect(reviewState({ bucket: "items", row: { decision: null, matchedBy: "type" } })).toMatchObject({ placement: "Included automatically", matchedBy: "RFI type", actions: [] });
  });
  it("no placement -> null", () => {
    expect(reviewState(null)).toBeNull();
  });
});

describe("neighbors", () => {
  const list = [{ id: "a" }, { id: "b" }, { id: "c" }];
  it("prev/next within the opened list", () => {
    expect(neighbors(list, "b")).toEqual({ index: 1, total: 3, prev: list[0], next: list[2] });
    expect(neighbors(list, "a").prev).toBeNull();
    expect(neighbors(list, "c").next).toBeNull();
  });
  it("not in the list -> no stepping", () => {
    expect(neighbors(list, "z")).toEqual({ index: -1, total: 3, prev: null, next: null });
    expect(neighbors(null, "a")).toEqual({ index: -1, total: 0, prev: null, next: null });
  });
});

describe("detailRows with unnamed ACC fields", () => {
  const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
  it("shows them under their neutral labels, marked, with dates formatted; never an id", () => {
    const rows = detailRows({
      rfi: {},
      customFields: [
        { label: "Vendor ref", value: "V-7" },
        { label: "Unnamed field 1", value: "Needs a site visit", unnamed: true },
        { label: "Unnamed field 3", value: "2026-10-30", unnamed: true, type: "date" },
        { label: "aaaaaaaa-0000-4000-8000-000000000001", value: "leaked" },
        { label: "Unnamed field 2", value: "", unnamed: true },
      ],
    });
    expect(rows).toEqual([
      { label: "Vendor ref", value: "V-7" },
      { label: "Unnamed field 1", value: "Needs a site visit", unnamed: true, hint: "This ACC field has no name yet — an admin can name it in Project setup → Fields." },
      { label: "Unnamed field 3", value: "10/30/2026", unnamed: true, hint: "This ACC field has no name yet — an admin can name it in Project setup → Fields." },
      { label: "Unnamed field", value: "leaked", unnamed: true, hint: "This ACC field has no name yet — an admin can name it in Project setup → Fields." },
    ]);
    for (const r of rows) for (const v of Object.values(r)) expect(String(v)).not.toMatch(UUID);
  });
});

describe("involvementText", () => {
  it("says why the RFI is listed, by source, with the first-sighting date; none -> null", () => {
    expect(involvementText({ source: "current", since: "2026-03-03T17:00:00+00:00" })).toBe(
      "Why it's here: NYA took part — first seen 03/03/2026 in ACC"
    );
    expect(involvementText({ source: "history", since: "2026-03-03T17:00:00+00:00" })).toBe(
      "Why it's here: NYA took part — first seen 03/03/2026 in the RFI's history"
    );
    expect(involvementText(null)).toBeNull();
    expect(involvementText(undefined)).toBeNull();
    expect(involvementText({ source: "current" })).toBeNull();
  });
});
