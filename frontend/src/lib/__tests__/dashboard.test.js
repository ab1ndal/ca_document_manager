// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from "vitest";
import {
  dataQualityRows,
  buildDashboardSheets,
  dashboardCell,
  dashboardFileName,
  dashboardUrl,
  dataQualityLines,
  formatDays,
  formatRate,
  pointLabel,
  pointLongLabel,
  readDashboardParams,
  rfiLink,
  writeDashboardParams,
  clearDashboardParams,
  engineerRows,
} from "../dashboard.js";
import { PAYLOAD } from "./dashboardFixture.js";

describe("formatting", () => {
  it("formatDays singular / plural / null", () => {
    expect(formatDays(1)).toBe("1 business day");
    expect(formatDays(4)).toBe("4 business days");
    expect(formatDays(0)).toBe("0 business days");
    expect(formatDays(null)).toBe("—");
  });
  it("formatRate", () => {
    expect(formatRate(0.6667)).toBe("67%");
    expect(formatRate(null)).toBe("—");
    expect(formatRate(0)).toBe("0%");
  });
  it("point labels", () => {
    expect(pointLabel("2026-11-30", "week")).toBe("Nov 30");
    expect(pointLabel("2026-11-30", "week", true)).toBe("This week (so far)");
    expect(pointLabel("2026-12-01", "month")).toBe("Dec 2026");
    expect(pointLabel("2026-12-01", "month", true)).toBe("This month (so far)");
    expect(pointLongLabel("2026-11-30", "week")).toBe("Week of 11/30/2026");
    expect(pointLongLabel("2026-12-01", "month")).toBe("December 2026");
  });
  it("rfiLink and dashboardUrl", () => {
    expect(rfiLink("p1", "0101")).toBe("?project=p1&rfi=0101&show=all");
    expect(dashboardUrl(null, 26)).toBe("/dashboard?weeks=26");
    expect(dashboardUrl("inc-3", 52, true)).toBe("/dashboard?view=inc-3&weeks=52&detail=1");
  });
});

describe("URL params", () => {
  beforeEach(() => window.history.replaceState({}, "", "/?project=p1&page=dashboard"));
  it("round trip with defaults dropped", () => {
    writeDashboardParams({ scope: "inc-3", weeks: 52 });
    expect(window.location.search).toBe("?project=p1&page=dashboard&scope=inc-3&weeks=52");
    expect(readDashboardParams()).toEqual({ scope: "inc-3", weeks: 52, person: null });
    writeDashboardParams({ scope: null, weeks: 26 });
    expect(window.location.search).toBe("?project=p1&page=dashboard");
  });
  it("ignores an unknown weeks value", () => {
    expect(readDashboardParams("?weeks=7")).toEqual({ scope: null, weeks: 26, person: null });
  });
  it("person param round-trips in the URL", () => {
    writeDashboardParams({ scope: null, weeks: 26, person: "reviewer" });
    expect(window.location.search).toBe("?project=p1&page=dashboard&person=reviewer");
    expect(readDashboardParams()).toEqual({ scope: null, weeks: 26, person: "reviewer" });
    writeDashboardParams({ scope: null, weeks: 26, person: null });
    expect(window.location.search).toBe("?project=p1&page=dashboard");
    expect(dashboardUrl(null, 26, false, "reviewer")).toBe("/dashboard?weeks=26&person=reviewer");
  });
  it("clear drops both", () => {
    writeDashboardParams({ scope: "x", weeks: 13, person: "engr" });
    clearDashboardParams();
    expect(window.location.search).toBe("?project=p1&page=dashboard");
  });
});

const ENGINEERS = {
  column: { id: "engr", name: "Engr" },
  rows: [
    { label: "Ana Zhou (AZ)", initials: "AZ", status: "active", awaitingNya: 5, overdue: 2, dueSoon: 1, oldestAgeDays: 6, lead: 4, member: 1 },
    { label: "Jane Doe (JD) (inactive)", initials: "JD", status: "inactive", awaitingNya: 2, overdue: 0, dueSoon: 0, oldestAgeDays: null, lead: 2, member: 0 },
  ],
  unassigned: { label: "No engineer assigned", awaitingNya: 3, overdue: 1, dueSoon: 0, oldestAgeDays: 2 },
  total: { awaitingNya: 9, overdue: 3, dueSoon: 1, oldestAgeDays: 6 },
};

describe("engineer sheet", () => {
  const meta = { project: "UCSF", scopeName: "All", dataAsOf: null, warnings: [] };
  it("engineer sheet rows match the table", () => {
    const sheet = buildDashboardSheets({ ...PAYLOAD, byEngineer: ENGINEERS }, meta).find((x) => x.name === "Open RFIs per engineer");
    expect(sheet.rows).toEqual(engineerRows(ENGINEERS));
    expect(sheet.rows.map((r) => r.label)).toEqual(["Ana Zhou (AZ)", "Jane Doe (JD) (inactive)", "No engineer assigned", "Total (each RFI once)"]);
    expect(sheet.columns[0].header).toBe("Engineer (Engr)");
    expect(JSON.stringify(sheet.rows)).not.toContain("engr");
  });
  it("no engineer sheet without person column", () => {
    const sheets = buildDashboardSheets({ ...PAYLOAD, byEngineer: { column: null, reason: "no_person_column" } }, meta);
    expect(sheets.map((x) => x.name)).not.toContain("Open RFIs per engineer");
    expect(sheets[0].rows.some((r) => /not exported \(this project has no project-wide Person column\)/.test(r.value))).toBe(true);
  });
});

describe("buildDashboardSheets", () => {
  const meta = { project: "UCSF", scopeName: "All RFIs NYA took part in", dataAsOf: PAYLOAD.dataAsOf, warnings: ["Sync is stale — data may be out of date"] };
  it("names the sheets in order, without initials when absent", () => {
    const names = buildDashboardSheets({ ...PAYLOAD, rfis: [] }, meta).map((s) => s.name);
    expect(names).toEqual(["Summary", "Weekly", "With NYA now", "Who holds it in ACC", "RFIs", "Data quality"]);
    const withInit = buildDashboardSheets({ ...PAYLOAD, byInitials: { rows: [] } }, meta).map((s) => s.name);
    expect(withInit).toContain("By response initials");
  });
  it("monthly sheet above 52 weeks", () => {
    const s = buildDashboardSheets({ ...PAYLOAD, series: { unit: "month", points: [] } }, meta);
    expect(s[1].name).toBe("Monthly");
  });
  it("summary lines", () => {
    const rows = buildDashboardSheets(PAYLOAD, meta)[0].rows;
    const text = rows.map((r) => `${r.item}: ${r.value}`);
    expect(text).toContain("Scope: All RFIs NYA took part in");
    expect(text).toContain("Period: last 26 weeks");
    expect(text).toContain("Warning: Sync is stale — data may be out of date");
    expect(text.some((t) => t.startsWith("Data as of: 12/04/2026"))).toBe(true);
    expect(text).toContain("On time: 81%: 34 of 42 answered by the ACC due date; 5 had no due date");
    expect(text).toContain("Moved on without a NYA answer: 6");
    expect(text).toContain("Due in the next 5 business days: 7");
    expect(text).toContain("Data quality: No received date (not in the timing numbers): 2");
    expect(text.some((t) => t.includes("holidays not excluded"))).toBe(true);
    expect(text.some((t) => t.startsWith("Data quality: Received date estimated"))).toBe(false);
  });
  it("never synced and null on-time rate", () => {
    const data = { ...PAYLOAD, window: { ...PAYLOAD.window, answered: null, answeredRate: null, onTime: null } };
    const text = buildDashboardSheets(data, { ...meta, dataAsOf: null, warnings: [] })[0].rows.map((r) => `${r.item}: ${r.value}`);
    expect(text).toContain("Data as of: never synced");
    expect(text).toContain("On time: —: No answers with a due date in this period");
    expect(text).toContain("Answered: —");
    expect(text.some((t) => t.startsWith("Response numbers: Not shown"))).toBe(true);
  });
  it("With NYA now sheet words", () => {
    const s = buildDashboardSheets(PAYLOAD, meta)[2];
    expect(s.rows[0]).toMatchObject({ awaiting: "Yes", role: "Assignee", overdue: "Yes" });
    expect(s.rows[1]).toMatchObject({ awaiting: "No", role: "Co-reviewer" });
  });
  it("RFIs sheet headers are words, null days stay blank", () => {
    const data = { ...PAYLOAD, rfis: [{ number: "0101", title: "Beam", status: "Open", group: "With NYA now", received: "2026-11-01T10:00:00+00:00", receivedReason: null, answered: null, businessDays: null, calendarDays: null, due: "2026-11-20", overdue: true, onTime: null, assignees: ["Acme"] }] };
    const s = buildDashboardSheets(data, meta).find((x) => x.name === "RFIs");
    const headers = s.columns.map((c) => c.header);
    for (const h of ["Received by NYA", "Received date source", "Responded by NYA", "Business days", "Calendar days", "Due (per ACC)"]) expect(headers).toContain(h);
    const bd = s.columns.find((c) => c.key === "businessDays");
    expect(bd.type).toBe("int");
    expect(dashboardCell(s.rows[0].businessDays, "int")).toBeNull();
    expect(dashboardCell(3, "int")).toBe(3);
    expect(dashboardCell("2026-11-20", "date")).toEqual(new Date(Date.UTC(2026, 10, 20)));
  });
  it("data quality lines only when > 0", () => {
    expect(dataQualityLines(PAYLOAD.dataQuality).map((l) => l.key)).toEqual(["noReceivedDate", "waitingSinceEstimated"]);
  });
  it("file name", () => {
    expect(dashboardFileName("UCSF", "INC 3", "2026-12-04_12-00")).toBe("Dashboard_UCSF_INC_3_2026-12-04_12-00.xlsx");
  });
});

describe("dataQualityRows", () => {
  const rfis = Array.from({ length: 60 }, (_, i) => ({ number: String(i), received: null, awaitingNya: i % 2 === 0, waitingSince: null }));
  it("filters by the per-RFI reason, never by the capped number list", () => {
    const out = dataQualityRows({ key: "noReceivedDate", numbers: ["0"], count: 60, more: 10 }, rfis);
    expect(out.rows).toHaveLength(60);
    expect(out.note).toBe("");
    expect(dataQualityRows({ key: "waitingSinceUnknown", numbers: [], count: 30, more: 0 }, rfis).rows).toHaveLength(30);
  });
  it("a reason the rows don't carry: the capped list with a loud note", () => {
    const out = dataQualityRows({ key: "earlyResponse", numbers: ["1", "2"], count: 52, more: 50 }, rfis);
    expect(out.rows.map((r) => r.number)).toEqual(["1", "2"]);
    expect(out.note).toBe("Showing the first 2 of 52 RFIs.");
  });
});
