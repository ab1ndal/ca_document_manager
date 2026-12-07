// @vitest-environment jsdom
import { describe, it, expect, vi } from "vitest";
import { ConflictError, TimeoutError } from "../api.js";
import {
  AUDIT_EXPORT_TIMEOUT_MS, HEALTH_STATES, auditQuery, describeBackoff, describeHealth, describeWarm,
  describeClear, describeAcc, downloadAuditCsv, healthSummary, ptDayBounds, readAdminLocation, writePeopleLink,
  sortProblemsFirst, writeAdminLocation, epochText,
} from "../admin.js";

const UUID = "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f";
const row = (state, over = {}) => ({ id: UUID, name: state, health: { state, reason: null, frozenSince: null }, ...over });

describe("admin data layer", () => {
  it("auditQuery omits empty filters", () => {
    expect(auditQuery({ project: "", actions: [], by: "", from: "", to: "" })).toBe("");
    const q = new URLSearchParams(auditQuery({ project: "firm", actions: ["a", "b"], by: "system" }, "CUR"));
    expect(q.get("project")).toBe("firm");
    expect(q.getAll("action")).toEqual(["a", "b"]);
    expect(q.get("by")).toBe("system");
    expect(q.get("cursor")).toBe("CUR");
    expect(q.has("since")).toBe(false);
  });

  it("ptDayBounds spans a DST change", () => {
    // 2026-03-08: PST -> PDT; 2026-11-01: PDT -> PST; until is the next PT midnight (exclusive)
    expect(ptDayBounds("2026-03-08", "2026-03-08")).toEqual({
      since: "2026-03-08T08:00:00.000Z", until: "2026-03-09T07:00:00.000Z",
    });
    expect(ptDayBounds("2026-11-01", "2026-11-01")).toEqual({
      since: "2026-11-01T07:00:00.000Z", until: "2026-11-02T08:00:00.000Z",
    });
    expect(ptDayBounds("", "bad")).toEqual({ since: null, until: null });
  });

  it("every health state has icon label tone", () => {
    for (const [state, v] of Object.entries(HEALTH_STATES)) {
      expect(v.icon, state).toBeTruthy();
      expect(v.label, state).toBeTruthy();
      expect(v.tone, state).toBeTruthy();
    }
  });

  it("describeHealth words every state and never returns raw ids or codes", () => {
    for (const state of [...Object.keys(HEALTH_STATES), "brand_new"]) {
      const d = describeHealth(row(state, { lastError: "sync_failed", scheduler: { failures: 2, skipTicks: 3 } }), { everySeconds: 600 });
      expect(d.label).toBeTruthy();
      expect(`${d.label} ${d.detail}`).not.toContain(UUID);
      expect(`${d.label} ${d.detail}`).not.toMatch(/_/);
    }
    expect(describeHealth(row("brand_new")).label).toBe("Unknown state");
    expect(describeHealth(row("not_syncable", { health: { state: "not_syncable", reason: "no_platform_project" } })).label)
      .toBe("Not set up: no platform project picked");
  });

  it("describeHealth words disconnected with the frozen-since PT time", () => {
    const d = describeHealth(row("disconnected", { health: { state: "disconnected", frozenSince: "2026-12-04T18:30:00+00:00" } }));
    expect(d.label).toBe("ACC disconnected: data frozen since 12/04/2026 10:30 AM PT");
  });

  it("healthSummary counts attention states incl. disconnected", () => {
    const rows = ["error", "backoff", "disconnected", "stale", "ok", "ok", "running"].map((s) => row(s));
    expect(healthSummary(rows)).toBe("4 need attention · 2 up to date");
    expect(healthSummary([row("ok")])).toBe("1 up to date");
  });

  it("describeBackoff estimates minutes", () => {
    expect(describeBackoff(3, 4, 600)).toBe("Paused after 3 failed syncs: tries again in ~40 min");
    expect(describeBackoff(1, 0, 600)).toMatch(/^Paused after 1 failed sync: /);
  });

  it("describeWarm words nothing_to_warm; describeClear words no back-off", () => {
    expect(describeWarm({ kicked: false, reason: "nothing_to_warm" })).toMatch(/^Nothing to warm yet/);
    expect(describeClear({ cleared: false, failures: 0 })).toMatch(/^Nothing to clear/);
    expect(describeClear({ cleared: true, failures: 3 })).toMatch(/3 failed syncs/);
  });

  it("describeAcc shows the account name to admins only", () => {
    const r = row("ok", { connected: true, account: { name: "Jo Doe" } });
    expect(describeAcc(r, { admin: true })).toBe("Connected as Jo Doe");
    expect(describeAcc(r)).toBe("Connected");
    expect(describeAcc(row("ok", { connected: false }))).toBe("Not connected");
  });

  it("sortProblemsFirst orders error > backoff > disconnected > stale > not_syncable > running > off_hours > ok then name", () => {
    const order = ["ok", "off_hours", "running", "not_syncable", "stale", "disconnected", "backoff", "error"];
    const rows = [...order.map((s) => row(s)), row("ok", { name: "Alpha" })];
    expect(sortProblemsFirst(rows).map((r) => r.name)).toEqual(["error", "backoff", "disconnected", "stale", "not_syncable", "running", "off_hours", "Alpha", "ok"]);
  });

  it("writeAdminLocation round-trips filters", () => {
    window.history.replaceState({}, "", "/?page=admin&project=p1");
    const filters = { project: "firm", actions: ["member_added", "view_updated"], by: "a@b.com", from: "2026-12-01", to: "2026-12-05" };
    writeAdminLocation("activity", filters);
    expect(readAdminLocation()).toEqual({ tab: "activity", filters, who: "" });
    expect(new URLSearchParams(window.location.search).get("project")).toBe("p1");
    writeAdminLocation("projects", {});
    expect(window.location.search).toBe("?page=admin&project=p1");
  });

  it("readAdminLocation keeps tab=people for an Admin, with a one-shot search", () => {
    window.history.replaceState({}, "", "/?page=admin&project=p1");
    writePeopleLink("Eleanor Siow");
    expect(readAdminLocation()).toMatchObject({ tab: "people", who: "Eleanor Siow" });
    writeAdminLocation("people", {});
    expect(window.location.search).toBe("?page=admin&project=p1&tab=people");
    expect(readAdminLocation().who).toBe("");
    window.history.replaceState({}, "", "/?page=admin&tab=activity&who=x");
    expect(readAdminLocation().who).toBe("");
  });

  it("downloadAuditCsv passes a timeout longer than the server budget and names the file", async () => {
    const api = { blob: vi.fn().mockResolvedValue(new Blob(["x"])) };
    const save = vi.fn();
    const name = await downloadAuditCsv(api, { by: "system" }, { save });
    expect(api.blob.mock.calls[0][0]).toBe("/api/admin/audit/export?by=system");
    expect(api.blob.mock.calls[0][1].timeoutMs).toBeGreaterThanOrEqual(180000);
    expect(AUDIT_EXPORT_TIMEOUT_MS).toBeGreaterThanOrEqual(180000);
    expect(name).toMatch(/^activity-log-.*\.csv$/);
    expect(save).toHaveBeenCalledWith(expect.any(Blob), name);
  });

  it("downloadAuditCsv surfaces too_large with count, and the byte limit with MB", async () => {
    const tooMany = { blob: vi.fn().mockRejectedValue(new ConflictError(null, { error: "audit_export_too_large", count: 25000, cap: 20000 })) };
    await expect(downloadAuditCsv(tooMany, {})).rejects.toThrow("25,000 entries match; narrow the dates or filters (limit 20,000).");
    const tooBig = { blob: vi.fn().mockRejectedValue(new ConflictError(null, { error: "audit_export_too_large", count: 9, cap: 20000, bytes: 180 * 1048576, byteCap: 50 * 1048576 })) };
    await expect(downloadAuditCsv(tooBig, {})).rejects.toThrow("about 180 MB; limit 50 MB");
  });

  it("downloadAuditCsv words a timeout as narrow the dates or filters", async () => {
    const api = { blob: vi.fn().mockRejectedValue(new TimeoutError(180000)) };
    await expect(downloadAuditCsv(api, {})).rejects.toThrow("The export took too long; narrow the dates or filters.");
  });

  it("epochText reads epoch seconds", () => {
    expect(epochText(Date.UTC(2026, 11, 4, 18, 30) / 1000)).toBe("12/04/2026 10:30 AM PT");
    expect(epochText(null)).toBe("");
  });
});

describe("operations helpers", () => {
  it("formatDuration: ms under a second, else seconds with one decimal, then minutes", async () => {
    const { formatDuration } = await import("../admin.js");
    expect(formatDuration(412.4)).toBe("412 ms");
    expect(formatDuration(1234)).toBe("1.2 s");
    expect(formatDuration(95000)).toBe("1 min 35 s");
    expect(formatDuration(0)).toBe("0 ms");
    expect(formatDuration(null)).toBe("–");
  });

  it("relativeAge: just now / minutes / hours / days", async () => {
    const { relativeAge } = await import("../admin.js");
    const now = new Date("2026-12-05T18:00:00Z");
    expect(relativeAge("2026-12-05T17:59:40Z", now)).toBe("just now");
    expect(relativeAge("2026-12-05T17:48:00Z", now)).toBe("12 min ago");
    expect(relativeAge("2026-12-05T15:00:00Z", now)).toBe("3 h ago");
    expect(relativeAge("2026-12-03T18:00:00Z", now)).toBe("2 d ago");
    expect(relativeAge(null, now)).toBe("");
  });

  it("routesByP95 sorts by the chosen window and drops routes with none in the last hour", async () => {
    const { routesByP95 } = await import("../admin.js");
    const routes = [
      { method: "GET", route: "/a", n: 9, p95_ms: 50, hour: { n: 0, p95_ms: null } },
      { method: "GET", route: "/b", n: 3, p95_ms: 900, hour: { n: 2, p95_ms: 10 } },
      { method: "POST", route: "/c", n: 4, p95_ms: 100, hour: { n: 1, p95_ms: 300 } },
    ];
    expect(routesByP95(routes, "start").map((r) => r.route)).toEqual(["/b", "/c", "/a"]);
    const hour = routesByP95(routes, "hour");
    expect(hour.map((r) => r.route)).toEqual(["/c", "/b"]);
    expect(hour[0]).toMatchObject({ n: 1, p95_ms: 300 });
  });

  it("syncRunStatus words every status; a stopped run reads Stopped (no heartbeat)", async () => {
    const { syncRunStatus } = await import("../admin.js");
    expect(syncRunStatus({ status: "ok" })).toBe("Done");
    expect(syncRunStatus({ status: "warning" })).toBe("Done with warnings");
    expect(syncRunStatus({ status: "error" })).toBe("Failed");
    expect(syncRunStatus({ status: "running" })).toBe("Running");
    expect(syncRunStatus({ status: "running", stopped: true })).toBe("Stopped (no heartbeat)");
    expect(syncRunStatus({ status: "weird" })).toBe("Other");
  });

  it("fullSyncDays: one row per Pacific day, newest first, a day without a full run is null (never 0)", async () => {
    const { fullSyncDays } = await import("../admin.js");
    const summary = {
      days: 3, since: "2026-12-03T00:00:00-08:00",
      rows: [
        { projectId: "p1", projectName: "Zeta", day: "2026-12-05", kind: "full", runs: 1, errors: 0, changed: 140 },
        { projectId: "p1", projectName: "Zeta", day: "2026-12-04", kind: "incremental", runs: 9, errors: 0, changed: null },
        { projectId: "p2", projectName: "Alpha", day: "2026-12-03", kind: "full", runs: 2, errors: 1, changed: 0 },
      ],
    };
    const { projects, days } = fullSyncDays(summary);
    expect(projects.map((p) => p.name)).toEqual(["Alpha", "Zeta"]);
    expect(days.map((d) => d.day)).toEqual(["2026-12-05", "2026-12-04", "2026-12-03"]);
    expect(days[0].cells.p1).toMatchObject({ changed: 140, runs: 1 });
    expect(days[1].cells.p1).toBeNull();
    expect(days[2].cells.p2).toMatchObject({ changed: 0, errors: 1 });
    expect(days[2].cells.p1).toBeNull();
  });
});
