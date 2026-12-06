// @vitest-environment jsdom
import { describe, it, expect, vi } from "vitest";
import { ConflictError, TimeoutError } from "../api.js";
import {
  AUDIT_EXPORT_TIMEOUT_MS, HEALTH_STATES, auditQuery, describeBackoff, describeHealth, describeWarm,
  describeClear, describeAcc, downloadAuditCsv, healthSummary, ptDayBounds, readAdminLocation,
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
    expect(readAdminLocation()).toEqual({ tab: "activity", filters });
    expect(new URLSearchParams(window.location.search).get("project")).toBe("p1");
    writeAdminLocation("projects", {});
    expect(window.location.search).toBe("?page=admin&project=p1");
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
