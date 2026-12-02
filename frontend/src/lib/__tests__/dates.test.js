import { describe, it, expect } from "vitest";
import { formatDate, formatDateTime, formatFileStamp } from "../dates.js";

describe("dates (Pacific Time)", () => {
  it("formats UTC morning as same PT day", () => expect(formatDate("2026-03-01T09:00:00Z")).toBe("03/01/2026"));
  it("applies PST shift", () => expect(formatDate("2026-03-01T05:00:00Z")).toBe("02/28/2026"));
  it("applies DST in datetime", () => expect(formatDateTime("2026-07-01T06:30:00Z")).toBe("06/30/2026 11:30 PM PT"));
  it("date-only has no tz shift", () => expect(formatDate("2026-03-01")).toBe("03/01/2026"));
  it("invalid returns raw, null returns empty", () => {
    expect(formatDate("garbage")).toBe("garbage");
    expect(formatDateTime("garbage")).toBe("garbage");
    expect(formatDate(null)).toBe("");
    expect(formatDateTime(undefined)).toBe("");
  });

  it("file stamp is Pacific and file-name safe", () => {
    expect(formatFileStamp("2026-07-01T06:30:00Z")).toBe("2026-06-30_23-30");
    expect(formatFileStamp("2026-03-01T20:05:00Z")).toBe("2026-03-01_12-05");
  });
});

describe("formatCalendarDate (due dates stored as midnight UTC)", () => {
  it("keeps the calendar day ACC shows, with no PT shift", async () => {
    const { formatCalendarDate, formatDate } = await import("../dates.js");
    expect(formatDate("2026-12-04T00:00:00.000Z")).toBe("12/03/2026"); // the bug: PT shift
    expect(formatCalendarDate("2026-12-04T00:00:00.000Z")).toBe("12/04/2026");
    expect(formatCalendarDate("2026-12-04")).toBe("12/04/2026");
    expect(formatCalendarDate(null)).toBe("");
    expect(formatCalendarDate("not a date")).toBe("not a date");
  });
});

describe("formatCalendarDate with epoch milliseconds", () => {
  it("reads a 13-digit epoch-ms number at midnight UTC as its stored UTC day", async () => {
    const { formatCalendarDate } = await import("../dates.js");
    expect(formatCalendarDate(1793318400000)).toBe("10/30/2026");
    // Same rule as the server: text, or a number not on a whole day, is never an epoch date.
    expect(formatCalendarDate("1793318400000")).toBe("1793318400000");
    expect(formatCalendarDate("2024010112345")).toBe("2024010112345");
    expect(formatCalendarDate(2024010112345)).toBe("2024010112345");
    expect(formatCalendarDate(1793318400001)).toBe("1793318400001");
    expect(formatCalendarDate("2026-10-30")).toBe("10/30/2026");
    expect(formatCalendarDate(12345)).toBe("12345");
    expect(formatCalendarDate(1793318400000.5)).toBe("1793318400000.5");
  });
});
