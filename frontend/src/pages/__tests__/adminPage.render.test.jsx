// @vitest-environment jsdom
// The firm admin page: tabs by role, the Projects tab (health, coverage, actions), the activity
// log (filters in the URL, count, paging, export), Settings and Server. Never ids on screen.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import AdminPage from "../AdminPage.jsx";
import ProjectSwitcher from "../../components/ProjectSwitcher.jsx";
import { ConflictError } from "../../lib/api.js";

const P1 = "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f";
const P2 = "0a1b2c3d-4a5b-4c6d-8e7f-6f1c2d3e4a5b";
const ADMIN = { name: "Ada", isAdmin: true, isPrincipal: false };
const PRINCIPAL = { name: "Pat", isAdmin: false, isPrincipal: true };

const overview = (over = {}) => ({
  version: "2.1", now: "2026-12-05T18:00:00+00:00", viewer: "admin",
  scheduler: { enabled: true, every: 600, incrementalHours: [6, 20] },
  projects: [
    { id: P1, name: "Zeta Hospital", status: "active", connected: true, running: false,
      health: { state: "ok", reason: null, frozenSince: null }, lastIncrementalSuccessAt: "2026-12-05T17:50:00+00:00",
      account: { name: "Jo Doe", email: "jo@x.com" }, lastError: null },
    { id: P2, name: "Alpha Lab", status: "active", connected: true, running: false,
      health: { state: "error", reason: null, frozenSince: null }, lastIncrementalSuccessAt: "2026-12-05T10:00:00+00:00",
      account: { name: "Jo Doe" }, lastError: `GET https://acc/x/${P2} 500` },
  ],
  ...over,
});

function makeApi(routes = {}) {
  const calls = [];
  const resolve = (method, path, body) => {
    calls.push({ method, path, body });
    const key = Object.keys(routes).filter((k) => `${method} ${path}`.startsWith(k)).sort((a, b) => b.length - a.length)[0];
    if (!key) return new Promise(() => {});
    const v = routes[key];
    return typeof v === "function" ? v(path, body) : Promise.resolve(v);
  };
  const projectPosts = [];
  const api = {
    calls,
    projectPosts,
    get: vi.fn((path) => resolve("GET", path)),
    post: vi.fn((path, body) => resolve("POST", path, body)),
    blob: vi.fn((path, opts) => resolve("BLOB", path, opts)),
    forProject: (pid) => ({ post: vi.fn((path, body) => { projectPosts.push({ pid, path, body }); return Promise.resolve({ started: true }); }) }),
  };
  return api;
}

const baseRoutes = () => ({
  "GET /api/admin/overview": overview(),
  "GET /api/admin/coverage": { projects: { [P1]: { historyUnread: 0, goneFromAcc: 0, detailWaiting: 0, ungrouped: 0, historyInaccessible: 0 }, [P2]: { error: "unavailable" } } },
  "GET /api/admin/projects/": { project: { id: P1 }, health: {}, coordinator: { running: false }, scheduler: { failures: 0, skipTicks: 0 }, prewarm: null, coverage: { notAvailable: "archived" } },
  "GET /api/admin/audit/facets": {
    actions: [{ action: "member_added", label: "Member added", group: "Members and access" }, { action: "decision_set", label: "Decision made", group: "Decisions" }],
    by: ["system", "ada@x.com"], projects: [{ id: P1, name: "Zeta Hospital" }],
  },
  "GET /api/admin/audit/count": { count: 1240, overCap: false, cap: 20000 },
  "GET /api/admin/audit": { entries: [{ at: "2026-12-05T17:00:00+00:00", by: "ada@x.com", project: { id: P1, name: "Zeta Hospital" }, action: "view_updated", label: "View changed", summary: "Changed a private view" }], next: null },
  "GET /api/admin/settings": { appVersion: "2.1", appEnv: "prod", authMode: "entra", databaseKind: "azure", databaseHost: "db.example", databasePort: 5432, databaseName: "cadocmgr", frontendOrigins: ["https://app"], apsClientId: "abc123", apsRedirectUri: "https://api/callback", firmAdmins: ["ada@x.com"], firmPrincipals: [], tokenEncryptionKeys: 2, tokenPlaintextAllowed: false, schedulerEnabled: true, syncEverySeconds: 600, fullSyncEverySeconds: 86400, incrementalSyncHoursPt: [6, 20], fullSyncHoursPt: [1, 5], maxConcurrentSyncs: 2, viewPrewarm: true, prewarmPoolSize: 2, groupBuildWaitSeconds: 2, fieldCatalogSourceIgnored: false },
  "GET /api/admin/server": { version: "2.1", process: { uptime_s: 3600, rss_mb: 200, threads: 12 }, pools: { request: { pool_size: 4, pool_available: 3, requests_waiting: 0 } }, threads: { limit: 40, busy: 1 },
    acc: { calls: [{ projectName: "Zeta Hospital", method: "GET", path: "rfis", status: 200, n: 5 }], retries: [], truncated: [] },
    caches: { groups: { size: 2, max: 12, hits: 4, misses: 1, waits: 0, fallbacks: 0, evictions: 0, byProject: [{ projectName: "Zeta Hospital", groups: 2 }] }, rowMemos: { size: 1, max: 6 }, rowSnapshots: { projects: 1, max: 6 }, prewarm: { enabled: true, remembered: 3, passes: [{ projectName: "Zeta Hospital", at: 1796000000, built: 2, total: 3, ms: 120, restarted: 0, failures: 0 }] } },
    scheduler: { enabled: true, every: 600, lastTickAt: "2026-12-05T17:55:00+00:00", projects: [{ projectName: "Zeta Hospital", result: "started", failures: 0, skipTicks: 0 }] } },
});

beforeEach(() => {
  window.history.replaceState({}, "", "/?page=admin");
  window.matchMedia = undefined;
});
afterEach(() => cleanup());

const noIds = (container) => {
  expect(container.textContent).not.toContain(P1);
  expect(container.textContent).not.toContain(P2);
};

describe("admin page shell", () => {
  it("admin page shows tabs for admins", async () => {
    render(<AdminPage api={makeApi(baseRoutes())} me={ADMIN} onBack={() => {}} />);
    const tabs = screen.getAllByRole("tab").map((t) => t.textContent);
    expect(tabs).toEqual(["Projects", "People", "Activity log", "Settings", "Server"]);
    expect(screen.getByRole("heading", { name: "Admin" })).toBeTruthy();
    await screen.findByText("Alpha Lab");
  });

  it("principal sees projects only, no tab bar and no ops columns", async () => {
    const api = makeApi(baseRoutes());
    const { container } = render(<AdminPage api={api} me={PRINCIPAL} onBack={() => {}} />);
    expect(screen.queryAllByRole("tab")).toHaveLength(0);
    expect(screen.getByRole("heading", { name: "Projects overview" })).toBeTruthy();
    await screen.findByText("Alpha Lab");
    expect(screen.queryByText("Show coverage")).toBeNull();
    expect(screen.queryByText(/Jo Doe/)).toBeNull();
    expect(screen.queryByText(/Details/)).toBeNull();
    noIds(container);
  });

  it("the tab is kept in the URL; a server tab opens from initialTab", async () => {
    render(<AdminPage api={makeApi(baseRoutes())} me={ADMIN} onBack={() => {}} initialTab="server" />);
    await screen.findByText(/Since the server started at/);
    expect(new URLSearchParams(window.location.search).get("tab")).toBe("server");
  });

  it("switcher shows the entry only to firm roles, named per role, with unique names", () => {
    const projects = [{ id: P1, name: "Zeta", permissions: ["manage_members"] }, { id: P2, name: "Alpha", permissions: [] }];
    const names = () => screen.getAllByRole("button").map((b) => b.getAttribute("title") || b.textContent);
    const { rerender } = render(<ProjectSwitcher projects={projects} projectId={P1} onChange={() => {}} onShowAll={() => {}} onOpenSetup={() => {}} onNewProject={() => {}} onOpenAdmin={() => {}} isAdmin />);
    expect(screen.getByTitle("Admin")).toBeTruthy();
    expect(new Set(names()).size).toBe(names().length);
    rerender(<ProjectSwitcher projects={projects} projectId={P1} onChange={() => {}} onShowAll={() => {}} onOpenAdmin={() => {}} isAdmin={false} />);
    expect(screen.getByTitle("Projects overview")).toBeTruthy();
    expect(new Set(names()).size).toBe(names().length);
    rerender(<ProjectSwitcher projects={projects} projectId={P1} onChange={() => {}} onShowAll={() => {}} isAdmin={false} />);
    expect(screen.queryByTitle("Admin")).toBeNull();
    expect(screen.queryByTitle("Projects overview")).toBeNull();
  });
});

describe("projects tab", () => {
  it("rows sorted problems first, summary counts attention, badges labelled with hidden icons, no ids", async () => {
    const { container } = render(<AdminPage api={makeApi(baseRoutes())} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    const rows = screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("rowheader")[0].textContent);
    expect(rows).toEqual(["Alpha Lab", "Zeta Hospital"]);
    expect(screen.getByTestId("health-summary").textContent).toMatch(/^1 needs attention · 1 up to date/);
    for (const badge of container.querySelectorAll("[data-health]")) {
      expect(badge.textContent.trim()).not.toBe("");
      expect(badge.querySelector("svg").getAttribute("aria-hidden")).toBe("true");
    }
    expect(screen.getAllByText("Connected as Jo Doe").length).toBeGreaterThan(0);
    expect(screen.queryByText(/https:\/\/acc/)).toBeNull(); // raw error only in the sheet
    noIds(container);
  });

  it("coverage is a Show coverage button until loaded; zero is a dash, a failure Couldn't read", async () => {
    const api = makeApi(baseRoutes());
    render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    expect(api.calls.some((c) => c.path.startsWith("/api/admin/coverage"))).toBe(false);
    fireEvent.click(screen.getAllByRole("button", { name: "Show coverage" })[0]);
    await screen.findByText("Couldn't read");
    expect(screen.getAllByText("–").length).toBeGreaterThan(0);
  });

  it("running icon spins only under motion-safe", async () => {
    const routes = baseRoutes();
    routes["GET /api/admin/overview"] = overview({ projects: [{ ...overview().projects[0], running: true, health: { state: "running" } }] });
    const { container } = render(<AdminPage api={makeApi(routes)} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Syncing");
    const svg = container.querySelector('[data-health="running"] svg');
    expect(svg.getAttribute("class")).toContain("motion-safe:animate-spin");
    expect(svg.getAttribute("class")).not.toMatch(/(^| )animate-spin/);
  });

  it("disconnected badge reads the frozen-since time", async () => {
    const routes = baseRoutes();
    routes["GET /api/admin/overview"] = overview({ projects: [{ ...overview().projects[0], connected: false, health: { state: "disconnected", frozenSince: "2026-12-04T18:30:00+00:00" } }] });
    render(<AdminPage api={makeApi(routes)} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("ACC disconnected: data frozen since 12/04/2026 10:30 AM PT");
    expect(screen.getByTestId("health-summary").textContent).toMatch(/^1 needs attention/);
  });

  it("full sync asks for confirmation; raw error only under technical detail", async () => {
    const api = makeApi(baseRoutes());
    render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    fireEvent.click(screen.getByRole("button", { name: "Details for Alpha Lab" }));
    await screen.findByText("Technical detail");
    fireEvent.click(screen.getByRole("button", { name: "Full sync…" }));
    expect(await screen.findByText("Run a full sync?")).toBeTruthy();
    expect(api.projectPosts).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Start full sync" }));
    await screen.findByText("Full sync started.");
    expect(api.projectPosts[0]).toEqual({ pid: P2, path: "/sync", body: { mode: "full" } });
  });

  it("clear back-off with no back-off says nothing to clear; warm nothing_to_warm is worded", async () => {
    const routes = baseRoutes();
    routes["POST /api/admin/projects/"] = (path) => Promise.resolve(path.endsWith("/prewarm") ? { kicked: false, reason: "nothing_to_warm" } : { cleared: false, failures: 0 });
    render(<AdminPage api={makeApi(routes)} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    fireEvent.click(screen.getByRole("button", { name: "Details for Zeta Hospital" }));
    fireEvent.click(await screen.findByRole("button", { name: "Clear back-off…" }));
    fireEvent.click(await screen.findByRole("button", { name: "Clear back-off" }));
    await screen.findByText(/^Nothing to clear/);
    fireEvent.click(screen.getByRole("button", { name: "Warm views now…" }));
    fireEvent.click(await screen.findByRole("button", { name: "Warm views" }));
    await screen.findByText(/^Nothing to warm yet/);
  });

  it("auto refresh pauses when hidden", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = makeApi(baseRoutes());
      render(<AdminPage api={api} me={PRINCIPAL} onBack={() => {}} />);
      await screen.findByText("Alpha Lab");
      const n = () => api.calls.filter((c) => c.path === "/api/admin/overview").length;
      const before = n();
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      act(() => { document.dispatchEvent(new Event("visibilitychange")); });
      await act(async () => { vi.advanceTimersByTime(130000); });
      expect(n()).toBe(before);
      Object.defineProperty(document, "hidden", { configurable: true, get: () => false });
      act(() => { document.dispatchEvent(new Event("visibilitychange")); });
      expect(n()).toBe(before + 1);
    } finally {
      vi.useRealTimers();
      delete document.hidden;
    }
  });

  it("below md rows render as cards", async () => {
    window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
    render(<AdminPage api={makeApi(baseRoutes())} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    expect(screen.getAllByTestId("project-card")).toHaveLength(2);
    expect(screen.queryByRole("table")).toBeNull();
  });

  it("a failed overview is loud with Retry", async () => {
    let fail = true;
    const routes = baseRoutes();
    routes["GET /api/admin/overview"] = () => (fail ? Promise.reject(Object.assign(new Error("x"), { status: 500 })) : Promise.resolve(overview()));
    render(<AdminPage api={makeApi(routes)} me={ADMIN} onBack={() => {}} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Couldn't load the projects.");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByText("Alpha Lab");
  });
});

describe("activity log tab", () => {
  const open = async (api) => {
    window.history.replaceState({}, "", "/?page=admin&tab=activity");
    const view = render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Changed a private view");
    return view;
  };

  it("filters write the URL and refetch; the count shows; clear filters resets", async () => {
    const api = makeApi(baseRoutes());
    const { container } = await open(api);
    await screen.findByText("1,240 entries match");
    expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
    await screen.findByRole("option", { name: "Zeta Hospital" });
    fireEvent.change(screen.getByLabelText("Project"), { target: { value: "firm" } });
    expect(new URLSearchParams(window.location.search).get("logProject")).toBe("firm");
    await waitFor(() => expect(api.calls.some((c) => c.path === "/api/admin/audit?project=firm")).toBe(true));
    fireEvent.change(screen.getByLabelText("Action"), { target: { value: "g:Members and access" } });
    expect(new URLSearchParams(window.location.search).getAll("action")).toEqual(["member_added"]);
    fireEvent.click(await screen.findByRole("button", { name: "Clear filters" }));
    expect(window.location.search).toBe("?page=admin&tab=activity");
    noIds(container);
  });

  it("System is listed first in the person filter", async () => {
    const { container } = await open(makeApi(baseRoutes()));
    await waitFor(() => expect(container.querySelectorAll("#audit-people option").length).toBe(2));
    expect(container.querySelector("#audit-people option").getAttribute("value")).toBe("System");
  });

  it("over cap disables export with the reason", async () => {
    const routes = baseRoutes();
    routes["GET /api/admin/audit/count"] = { count: 20001, overCap: true, cap: 20000 };
    await open(makeApi(routes));
    await screen.findByText("More than 20,000 entries match");
    expect(screen.getByRole("button", { name: "Export CSV" }).disabled).toBe(true);
    expect(screen.getByText(/narrow the dates or filters \(limit 20,000\)/)).toBeTruthy();
  });

  it("load more appends; end of the log after the last page", async () => {
    const routes = baseRoutes();
    routes["GET /api/admin/audit"] = (path) => Promise.resolve(path.includes("cursor=C1")
      ? { entries: [{ at: "2026-12-04T17:00:00+00:00", by: "system", project: null, action: "x_y", label: "X y", summary: "Details are in the export" }], next: null }
      : { entries: [{ at: "2026-12-05T17:00:00+00:00", by: "ada@x.com", project: null, action: "view_updated", label: "View changed", summary: "Changed a private view" }], next: "C1" });
    await open(makeApi(routes));
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("Details are in the export");
    expect(screen.getByText("End of the log")).toBeTruthy();
    expect(screen.getAllByRole("listitem").filter((li) => li.closest('[aria-label="Activity log entries"]'))).toHaveLength(2);
  });

  it("export over cap (409 race) shows the count and the limit; success names the file", async () => {
    const routes = baseRoutes();
    routes["BLOB /api/admin/audit/export"] = () => Promise.reject(new ConflictError(null, { error: "audit_export_too_large", count: 20005, cap: 20000 }));
    await open(makeApi(routes));
    await screen.findByText("1,240 entries match");
    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    await screen.findByText("20,005 entries match; narrow the dates or filters (limit 20,000).");
  });
});

describe("settings and server tabs", () => {
  it("settings shows the key count, not keys, and copies the client id", async () => {
    window.history.replaceState({}, "", "/?page=admin&tab=settings");
    const writeText = vi.fn().mockResolvedValue();
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    render(<AdminPage api={makeApi(baseRoutes())} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Keys configured");
    expect(screen.getByText("Keys configured").nextSibling.textContent).toBe("2");
    fireEvent.click(screen.getByRole("button", { name: "Copy the client id" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("abc123"));
  });

  it("server tab says since start, maps rows to names, refresh is manual with updated time", async () => {
    window.history.replaceState({}, "", "/?page=admin&tab=server");
    const api = makeApi(baseRoutes());
    const { container } = render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    await screen.findByText(/Since the server started at/);
    expect(screen.getByText(/reset when it restarts/)).toBeTruthy();
    expect(screen.getAllByText("Zeta Hospital").length).toBeGreaterThan(0);
    expect(screen.getByText(/^Updated /)).toBeTruthy();
    const n = api.calls.filter((c) => c.path === "/api/admin/server").length;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(api.calls.filter((c) => c.path === "/api/admin/server").length).toBe(n + 1));
    expect(container.querySelector("th.sticky")).toBeTruthy();
    expect(container.querySelector(".overflow-x-auto table")).toBeTruthy();
  });
});

describe("reconnect link", () => {
  it("a disconnected row links admins to the project's setup page", async () => {
    const routes = baseRoutes();
    routes["GET /api/admin/overview"] = overview({ projects: [{ ...overview().projects[0], connected: false, health: { state: "disconnected", frozenSince: null } }] });
    const onOpenProjectSetup = vi.fn();
    render(<AdminPage api={makeApi(routes)} me={ADMIN} onBack={() => {}} onOpenProjectSetup={onOpenProjectSetup} />);
    fireEvent.click(await screen.findByRole("button", { name: "Reconnect on the setup page" }));
    expect(onOpenProjectSetup).toHaveBeenCalledWith(P1);
  });
});

describe("server tab operations sections", () => {
  const RUN = { id: 41, projectId: P1, projectName: "Zeta Hospital", platformProjectName: "UCSF ACC", kind: "full", trigger: "scheduled",
    status: "error", startedAt: "2026-12-05T09:00:00+00:00", finishedAt: "2026-12-05T09:02:00+00:00", durationMs: 120000, changed: 12,
    error: "GET https://acc/rfis 500 Internal Server Error: a long message that has to wrap and is never cut", accCalls: 30, warningCount: 1, stopped: false };
  const opsRoutes = () => {
    const r = baseRoutes();
    r["GET /api/admin/server"] = {
      ...r["GET /api/admin/server"],
      process: {
        uptime_s: 3600, rss_mb: 200, threads: 12,
        routes: [
          { method: "GET", route: "/api/projects/{pid}/views/{vid}/rows", n: 50, errors: 1, p50_ms: 80, p95_ms: 400, p99_ms: 900, hour: { n: 5, errors: 0, p50_ms: 70, p95_ms: 120, p99_ms: 150 } },
          { method: "POST", route: "/api/projects/{pid}/sync", n: 4, errors: 0, p50_ms: 30, p95_ms: 60, p99_ms: 70, hour: { n: 2, errors: 1, p50_ms: 900, p95_ms: 2500, p99_ms: 2600 } },
          { method: "GET", route: "/api/me", n: 9, errors: 0, p50_ms: 5, p95_ms: 9, p99_ms: 11, hour: { n: 0, errors: 0, p50_ms: null, p95_ms: null, p99_ms: null } },
        ],
        projects: [{ project: P1, n: 54, errors: 1, slow: 0 }],
        views: { hit: { n: 40, p50_ms: 3, p95_ms: 8 }, incremental: { n: 6, p50_ms: 90, p95_ms: 200 }, full: { n: 2, p50_ms: 1400, p95_ms: 2100 } },
        client: { errors: 7, errors_hour: 3, dropped: 1, view_load: { n: 20, p50_ms: 600, p95_ms: 1800, p99_ms: 2500, retried: 2, outcomes: { ok: 18, timeout: 2 } }, projects: [{ project: P1, n: 20, p50_ms: 600, p95_ms: 1800 }] },
      },
    };
    r["GET /api/admin/sync-runs/summary"] = { days: 3, since: "2026-12-03T00:00:00-08:00", tz: "America/Los_Angeles", rows: [
      { projectId: P1, projectName: "Zeta Hospital", day: "2026-12-05", kind: "full", runs: 1, errors: 0, changed: 140, p95Ms: 90000 },
      { projectId: P1, projectName: "Zeta Hospital", day: "2026-12-03", kind: "full", runs: 1, errors: 0, changed: 4, p95Ms: 60000 },
      { projectId: P1, projectName: "Zeta Hospital", day: "2026-12-04", kind: "incremental", runs: 9, errors: 0, changed: null, p95Ms: 3000 },
    ] };
    r["GET /api/admin/sync-runs/"] = { ...RUN, counts: { changed: 12, rfis: 800 }, warnings: ["records read failed for 2 RFIs"], durationsMs: { search: 4000, details: 90000 }, acc: { "GET rfis/search": 20 } };
    r["GET /api/admin/sync-runs"] = (path) => Promise.resolve(path.includes("before=")
      ? { runs: [{ ...RUN, id: 7, status: "ok", error: null, changed: 1, startedAt: "2026-12-04T09:00:00+00:00" }], next: null }
      : { runs: [RUN, { ...RUN, id: 40, kind: "incremental", status: "running", stopped: true, error: null, durationMs: null }], next: 40 });
    return r;
  };
  const openServer = async (routes = opsRoutes()) => {
    window.history.replaceState({}, "", "/?page=admin&tab=server");
    const api = makeApi(routes);
    const utils = render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    await screen.findByText(/Since the server started at/);
    return { api, ...utils };
  };

  it("requests sorted by p95 with a last hour / since start toggle; server total and view build labelled apart", async () => {
    await openServer();
    const table = screen.getByRole("table", { name: "Requests per route" });
    const routes = () => within(table).getAllByRole("rowheader").map((h) => h.textContent);
    expect(routes()).toEqual(["POST /api/projects/{pid}/sync", "GET /api/projects/{pid}/views/{vid}/rows"]);
    expect(screen.getByText(/Server total \(incl\. compression\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("radio", { name: "Since start" }));
    const t2 = screen.getByRole("table", { name: "Requests per route" });
    expect(within(t2).getAllByRole("rowheader").map((h) => h.textContent)[0]).toBe("GET /api/projects/{pid}/views/{vid}/rows");
    expect(within(t2).getAllByRole("rowheader")).toHaveLength(3);
    const views = screen.getByRole("table", { name: "View builds" });
    expect(within(views).getByText("Cached")).toBeTruthy();
    expect(within(views).getByText("Full rebuild")).toBeTruthy();
    expect(within(views).getByText("1.4 s")).toBeTruthy();
  });

  it("browser: errors in the last hour and view-load percentiles", async () => {
    await openServer();
    expect(screen.getByText("Errors, last hour").nextSibling.textContent).toBe("3");
    expect(screen.getByText("View load p95").nextSibling.textContent).toBe("1.8 s");
  });

  it("recent syncs: stopped worded, kind filter refetches, load more pages with before, a row expands via the detail request", async () => {
    const { api, container } = await openServer();
    const table = await screen.findByRole("table", { name: "Recent syncs" });
    expect(within(table).getByText("Stopped (no heartbeat)")).toBeTruthy();
    expect(within(table).getAllByText("2 min 0 s").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Load more syncs" }));
    await screen.findByText("Done");
    expect(api.calls.some((c) => c.path.includes("/api/admin/sync-runs?") && c.path.includes("before=40"))).toBe(true);
    expect(screen.getByText("No more syncs.")).toBeTruthy();
    fireEvent.click(within(table).getAllByRole("button", { name: /Show details/ })[0]);
    expect(await screen.findByText("records read failed for 2 RFIs")).toBeTruthy();
    expect(screen.getByText(/a long message that has to wrap and is never cut/)).toBeTruthy();
    expect(api.calls.some((c) => c.path === "/api/admin/sync-runs/41")).toBe(true);
    fireEvent.change(screen.getByLabelText("Kind"), { target: { value: "full" } });
    await waitFor(() => expect(api.calls.some((c) => c.path.includes("kind=full"))).toBe(true));
    noIds(container);
  });

  it("14-day summary: a day without a full sync reads No full sync, never 0; over 100 is marked", async () => {
    await openServer();
    const table = await screen.findByRole("table", { name: "Full syncs per day" });
    expect(within(table).getAllByText("No full sync")).toHaveLength(1);
    expect(within(table).getByText("140").closest("td").textContent).toMatch(/over 100/);
    expect(within(table).getByText("4").closest("td").textContent).not.toMatch(/over 100/);
  });

  it("a failed sync-runs read is loud with Retry", async () => {
    const routes = opsRoutes();
    let fail = true;
    routes["GET /api/admin/sync-runs"] = () => (fail ? Promise.reject(new Error("boom")) : Promise.resolve({ runs: [], next: null }));
    await openServer(routes);
    const alert = await screen.findByText(/Couldn't load the recent syncs/);
    fail = false;
    fireEvent.click(within(alert.closest("[role=alert]")).getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No syncs recorded yet.")).toBeTruthy();
  });
});

describe("RFI numbers on the Projects tab", () => {
  const responses = { asOf: "2026-12-05T18:00:00+00:00", weeks: 26, building: false,
    projects: [{ project: { id: P1, name: "Zeta Hospital" }, pms: ["Jo Doe"], awaitingNya: 9, answeredWaitingOnOthers: 0,
      overdue: 2, dueToday: 0, oldestAgeDays: 5, onTime: { onTime: 3, late: 1, noDueDate: 0, rate: 0.75 }, medianDays: 4,
      responses: 4, received: 6, asOf: "2026-12-05T18:00:00+00:00", updating: false }] };

  it("principal lands on RFI numbers first, loaded once", async () => {
    window.history.replaceState({}, "", "/?page=admin");
    const api = makeApi({ ...baseRoutes(), "GET /api/admin/responses": responses });
    render(<AdminPage api={api} me={PRINCIPAL} onBack={() => {}} />);
    const numbers = await screen.findByRole("region", { name: "RFI numbers" });
    expect(await within(numbers).findByText("2 overdue")).toBeTruthy();
    expect(api.calls.filter((c) => c.path === "/api/admin/responses")).toHaveLength(1);
  });

  it("admin toggle switches to RFI numbers and keeps view=numbers in the URL", async () => {
    window.history.replaceState({}, "", "/?page=admin");
    const api = makeApi({ ...baseRoutes(), "GET /api/admin/responses": responses });
    render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    expect(api.calls.some((c) => c.path === "/api/admin/responses")).toBe(false);
    fireEvent.click(await screen.findByRole("button", { name: "RFI numbers" }));
    expect(await screen.findByText("2 overdue")).toBeTruthy();
    expect(window.location.search).toContain("view=numbers");
    expect(api.calls.filter((c) => c.path === "/api/admin/responses")).toHaveLength(1);
  });
});

describe("submittals on the Projects tab", () => {
  const subKinds = {
    submittal: {
      health: { running: false, lastIncrementalSuccessAt: "2026-12-05T17:40:00+00:00", lastFullSuccessAt: "2026-12-05T09:10:00+00:00", lastError: "ACC 500 https://acc/sub", detailCompleteAt: null },
      scheduler: { result: "backoff", failures: 2, skipTicks: 1, clearRequested: false },
      coordinator: { running: false, firstReadRunning: true, firstRead: { startedAt: "2026-12-05T17:30:00+00:00" } },
    },
  };

  it("shows a Submittals line per project with them and clears its own back-off", async () => {
    const routes = baseRoutes();
    const ov = overview();
    ov.projects[0] = { ...ov.projects[0], kinds: subKinds };
    routes["GET /api/admin/overview"] = ov;
    routes["GET /api/admin/projects/"] = { project: { id: P1 }, health: {}, coordinator: { running: false }, scheduler: { failures: 0, skipTicks: 0 }, prewarm: null, coverage: { notAvailable: "archived" }, kinds: subKinds };
    routes["POST /api/admin/projects/"] = () => Promise.resolve({ cleared: true, failures: 2 });
    const api = makeApi(routes);
    const { container } = render(<AdminPage api={api} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    // the overview line: one per project with submittals, worded (first read beats back-off)
    expect(screen.getByText(/Submittals: First full read running/)).toBeTruthy();
    expect(screen.getAllByText(/^Submittals:/)).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Details for Zeta Hospital" }));
    const section = await screen.findByRole("region", { name: "Submittals" });
    expect(within(section).getByText("Running, started 12/05/2026 9:30 AM PT")).toBeTruthy();
    expect(within(section).getByText(/^Paused after 2 failed syncs/)).toBeTruthy();
    expect(within(section).getByText("The last sync didn't finish. It will try again.")).toBeTruthy();
    fireEvent.click(within(section).getByRole("button", { name: "Clear submittals back-off…" }));
    fireEvent.click(await screen.findByRole("button", { name: "Clear submittals back-off" }));
    await screen.findByText(/^Back-off cleared after 2 failed syncs/);
    const post = api.calls.find((c) => c.method === "POST");
    expect(post.path).toBe(`/api/admin/projects/${encodeURIComponent(P1)}/backoff/clear?kind=submittal`);
    noIds(container);
    expect(document.body.textContent).not.toContain("_");
  });

  it("projects without submittals show no Submittals line or section", async () => {
    render(<AdminPage api={makeApi(baseRoutes())} me={ADMIN} onBack={() => {}} />);
    await screen.findByText("Alpha Lab");
    expect(screen.queryByText(/^Submittals:/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Details for Zeta Hospital" }));
    await screen.findByText("Coverage");
    expect(screen.queryByRole("region", { name: "Submittals" })).toBeNull();
  });
});
