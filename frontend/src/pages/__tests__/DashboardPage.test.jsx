// @vitest-environment jsdom
// Response dashboard page: tiles and their words, warnings, scope / weeks in the URL, a missing
// view falling back to project scope, side sheets with RFI links, export gating and audit.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import DashboardPage from "../DashboardPage.jsx";
import ProjectSwitcher from "../../components/ProjectSwitcher.jsx";
import { ApiError, NotFoundError } from "../../lib/api.js";
import { PAYLOAD } from "../../lib/__tests__/dashboardFixture.js";

vi.mock("../../lib/download.js", () => ({ downloadXlsx: vi.fn() }));

const PROJECT = { id: "p1", name: "UCSF", status: "active", permissions: ["view", "export"] };
const VIEWS = { views: [{ id: "inc-3", name: "INC 3" }, { id: "inc-4", name: "INC 4" }] };

const ENGR = { id: "engr", name: "Engr" };
const REVIEWER = { id: "reviewer", name: "Reviewer" };
const stats = (n, overdue = 0) => ({ awaitingNya: n, overdue, dueSoon: 1, oldestAgeDays: 4, rfis: { count: n, numbers: [], more: 0 } });
const ENGINEERS = {
  column: ENGR,
  rows: [
    { label: "Ana Zhou (AZ)", initials: "AZ", status: "active", lead: 4, member: 1, ...stats(5, 2) },
    { label: "Jane Doe (JD) (inactive)", initials: "JD", status: "inactive", lead: 2, member: 0, ...stats(2) },
  ],
  unassigned: { label: "No engineer assigned", ...stats(3) },
  total: stats(9, 2),
};

function makeApi(dashboard = () => Promise.resolve(PAYLOAD)) {
  return {
    get: vi.fn((path) => (path.startsWith("/views") ? Promise.resolve(VIEWS) : dashboard(path))),
    post: vi.fn(() => Promise.resolve({})),
  };
}

function renderPage(props = {}) {
  const api = props.api || makeApi();
  const onBack = vi.fn();
  render(
    <DashboardPage api={api} me={{ name: "Ada" }} project={props.project || PROJECT} projects={[props.project || PROJECT]}
      onSelectProject={() => {}} onShowProjects={() => {}} onBack={onBack} onLogout={() => {}} {...props} />
  );
  return { api, onBack };
}

beforeEach(() => window.history.replaceState({}, "", "/?project=p1&page=dashboard"));
afterEach(cleanup);

describe("DashboardPage", () => {
  it("RFIs turned off: a note and the way back, nothing asked of the server", async () => {
    const project = { ...PROJECT, itemKinds: ["submittal"] };
    const { api, onBack } = renderPage({ project });
    expect(await screen.findByText(/RFIs are turned off for this project/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Right now" })).toBeNull();
    expect(api.get).not.toHaveBeenCalled();
    const back = screen.getAllByRole("button", { name: "Back to CA Log" });
    expect(back.length).toBe(2);
    fireEvent.click(back[1]);
    expect(onBack).toHaveBeenCalled();
  });

  it("a project whose kinds are not known yet (list entry) shows the dashboard", async () => {
    renderPage({ project: { ...PROJECT, itemKinds: undefined } });
    expect(await screen.findByRole("region", { name: "Right now" })).toBeTruthy();
  });

  it("shows the tiles in two groups with their words", async () => {
    renderPage();
    expect(await screen.findByRole("region", { name: "Right now" })).toBeTruthy();
    expect(screen.getByRole("region", { name: "Last 26 weeks" })).toBeTruthy();
    expect(screen.getByText("With NYA now")).toBeTruthy();
    expect(screen.getByText((_, el) => el?.tagName === "P" && el.textContent === "4 business days")).toBeTruthy();
    expect(screen.getByText(/from 38 responses/)).toBeTruthy();
    expect(screen.getByText("72%")).toBeTruthy();
    expect(screen.getByText("81%")).toBeTruthy();
    expect(screen.getByText("34 of 42 answered by the Due (ACC) date; 5 had no due date")).toBeTruthy();
    expect(screen.getAllByText(/31 awaiting NYA/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/n =/)).toBeNull();
    expect(screen.queryByText(/across the project/)).toBeNull();
    expect(screen.getByText(/Data as of 12\/04\/2026/)).toBeTruthy();
  });

  it("view scope names the scope and the project count", async () => {
    const api = makeApi(() => Promise.resolve({ ...PAYLOAD, scope: { view: "inc-3", name: "INC 3" }, now: { ...PAYLOAD.now, withNyaNow: 9 } }));
    renderPage({ api, initialScope: "inc-3" });
    expect(await screen.findByText("With NYA now in INC 3")).toBeTruthy();
    expect(screen.getByText("of 43 across the project")).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith("/dashboard?view=inc-3&weeks=26");
    expect(window.location.search).toContain("scope=inc-3");
  });

  it("a missing view falls back to project scope with a notice", async () => {
    const api = makeApi((path) => (path.includes("view=gone") ? Promise.reject(new NotFoundError({ status: 404 })) : Promise.resolve(PAYLOAD)));
    window.history.replaceState({}, "", "/?project=p1&page=dashboard&scope=gone");
    renderPage({ api });
    expect(await screen.findByText(/That view is not available/)).toBeTruthy();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/dashboard?weeks=26"));
    expect(window.location.search).not.toContain("scope");
  });

  it("shows warnings and the stale sync line", async () => {
    const api = makeApi(() => Promise.resolve({ ...PAYLOAD, warnings: ["Sync is stale — data may be out of date"] }));
    renderPage({ api });
    expect(await screen.findByText("Sync is stale — data may be out of date")).toBeTruthy();
  });

  it("no identity: dashes, never 0%, and the reconnect notice", async () => {
    const data = {
      ...PAYLOAD, warnings: ["ACC disconnected — ask an admin"],
      window: { ...PAYLOAD.window, answered: null, answeredRate: null, onTime: null },
      responseTime: { respondedInWindow: null, responses: null, medianDays: null, p90Days: null },
    };
    renderPage({ api: makeApi(() => Promise.resolve(data)) });
    expect((await screen.findAllByText(/responses can't be counted/)).length).toBeGreaterThan(0);
    expect(screen.queryByText("0%")).toBeNull();
    expect(screen.getAllByText("—").length).toBeGreaterThan(2);
    expect(screen.getByText("No answers with a due date in this period")).toBeTruthy();
  });

  it("data quality lines only for counts > 0", async () => {
    renderPage();
    expect(await screen.findByText(/No received date \(not in the timing numbers\)/)).toBeTruthy();
    expect(screen.getByText(/Waiting since estimated/)).toBeTruthy();
    expect(screen.queryByText(/history for it not read yet/)).toBeNull();
  });

  it("stage 6 placeholder line gone", async () => {
    renderPage({ api: makeApi(() => Promise.resolve({ ...PAYLOAD, byEngineer: { column: null, reason: "no_person_column" }, personColumns: [] })) });
    expect(await screen.findByText("No project-wide Person column yet.")).toBeTruthy();
    expect(screen.queryByText(/will appear once the people directory is set up/)).toBeNull();
  });

  it("add person column prompt for PM only", async () => {
    const pm = { ...PROJECT, permissions: ["view", "export", "manage_members", "edit_settings"] };
    const body = { ...PAYLOAD, byEngineer: { column: null, reason: "no_person_column" }, personColumns: [] };
    renderPage({ project: pm, api: makeApi(() => Promise.resolve(body)) });
    expect(await screen.findByText(/Add a project-wide Person column to see open RFIs per engineer/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New Person column…" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("New NYA column")).toBeTruthy();
    cleanup();
    renderPage({ api: makeApi(() => Promise.resolve(body)) });
    expect(await screen.findByText("No project-wide Person column yet.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New Person column…" })).toBeNull();
  });

  it("engineer table renders sorted with total row", async () => {
    renderPage({ api: makeApi(() => Promise.resolve({ ...PAYLOAD, byEngineer: ENGINEERS, personColumns: [ENGR] })) });
    const fig = (await screen.findByText("Open RFIs per engineer")).closest("figure");
    const rows = within(fig).getAllByRole("row").map((r) => r.textContent);
    expect(rows[1]).toMatch(/^Ana Zhou \(AZ\)5/);
    expect(rows[2]).toMatch(/^Jane Doe \(JD\) \(inactive\)2/);
    expect(rows[3]).toMatch(/^No engineer assigned3/);
    expect(rows[4]).toMatch(/^Total \(each RFI once\)9/);
    expect(within(fig).getByText("An RFI with two engineers counts for both.")).toBeTruthy();
    expect(within(fig).queryByRole("combobox", { name: "Person column" })).toBeNull();
    expect(fig.textContent).not.toMatch(/[0-9a-f]{12}/);
  });

  it("Staff see the engineer table (per-engineer numbers for everyone with view)", async () => {
    const staff = { ...PROJECT, permissions: ["view"] };
    renderPage({ project: staff, api: makeApi(() => Promise.resolve({ ...PAYLOAD, byEngineer: ENGINEERS, personColumns: [ENGR] })) });
    const fig = (await screen.findByText("Open RFIs per engineer")).closest("figure");
    expect(within(fig).getByRole("rowheader", { name: /^Ana Zhou/ })).toBeTruthy();
  });

  it("picker shown only with several person columns", async () => {
    const api = makeApi(() => Promise.resolve({ ...PAYLOAD, byEngineer: ENGINEERS, personColumns: [ENGR, REVIEWER] }));
    renderPage({ api });
    expect(await screen.findByRole("combobox", { name: "Person column" })).toBeTruthy();
  });

  it("invalid person column falls back with notice", async () => {
    const api = makeApi((path) =>
      path.includes("person=gone")
        ? Promise.reject(new ApiError(400, { error: "invalid_person_column" }))
        : Promise.resolve({ ...PAYLOAD, byEngineer: ENGINEERS, personColumns: [ENGR] })
    );
    window.history.replaceState({}, "", "/?project=p1&page=dashboard&person=gone");
    renderPage({ api });
    expect(await screen.findByText("That Person column is no longer available; showing Engr.")).toBeTruthy();
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/dashboard?weeks=26"));
    expect(window.location.search).not.toContain("person");
    expect(screen.getByText("Open RFIs per engineer")).toBeTruthy();
  });

  it("overdue tile opens the sheet with RFI links", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Show overdue RFIs" }));
    const dialog = await screen.findByRole("dialog");
    const link = within(dialog).getByRole("link", { name: "0101" });
    expect(link.getAttribute("href")).toBe("?project=p1&rfi=0101&show=all");
  });

  it("answered, waiting on others opens its list", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: /12 answered, waiting on others/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("link", { name: "0200" })).toBeTruthy();
  });

  it("Show as table lists every point with its median", async () => {
    renderPage();
    const toggles = await screen.findAllByRole("button", { name: "Show as table" });
    fireEvent.click(toggles[0]);
    expect(toggles[0].getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByText("Week of 11/23/2026")).toBeTruthy();
    expect(screen.getByText("Week of 11/30/2026 (so far)")).toBeTruthy();
  });

  it("every chart is a figure with a caption", async () => {
    renderPage();
    await screen.findByText("Received and answered");
    expect(screen.getByText("Received 4, answered 2 in the last 26 weeks")).toBeTruthy();
    expect(document.querySelectorAll("figure figcaption").length).toBeGreaterThanOrEqual(3);
  });

  it("empty payload shows the empty text", async () => {
    const empty = { ...PAYLOAD, now: { ...PAYLOAD.now, withNyaNow: 0 }, window: { ...PAYLOAD.window, received: 0 }, series: { unit: "week", points: [] } };
    renderPage({ api: makeApi(() => Promise.resolve(empty)) });
    expect(await screen.findByText(/No RFIs with NYA yet in All RFIs NYA took part in/)).toBeTruthy();
  });

  it("a fetch error shows Retry and refetches", async () => {
    let n = 0;
    const api = makeApi(() => (n++ === 0 ? Promise.reject(new Error("x")) : Promise.resolve(PAYLOAD)));
    renderPage({ api });
    fireEvent.click(await screen.findByRole("button", { name: /Retry/ }));
    expect(await screen.findByText("72%")).toBeTruthy();
  });

  it("Back to CA Log calls onBack", async () => {
    const { onBack } = renderPage();
    fireEvent.click((await screen.findAllByRole("button", { name: /Back to CA Log/ }))[0]);
    expect(onBack).toHaveBeenCalled();
  });

  it("export is hidden without the export permission", async () => {
    renderPage({ project: { ...PROJECT, permissions: ["view"] } });
    await screen.findByText("72%");
    expect(screen.queryByRole("button", { name: /Export/ })).toBeNull();
  });

  it("export reads detail rows and audits kind dashboard", async () => {
    vi.doMock("@/lib/excel", () => ({ Workbook: class { constructor() { this.xlsx = { writeBuffer: async () => new ArrayBuffer(1) }; } addWorksheet() { return { getRow: () => ({}), addRow: () => ({ getCell: () => ({}) }), set columns(v) {} }; } } }));
    const api = makeApi((path) => Promise.resolve(path.includes("detail=1") ? { ...PAYLOAD, rfis: [{ number: "0101" }] } : PAYLOAD));
    renderPage({ api });
    fireEvent.click(await screen.findByRole("button", { name: /Export/ }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/audit/export", expect.objectContaining({ kind: "dashboard", rows: 1 }), expect.anything()));
    expect(api.get).toHaveBeenCalledWith("/dashboard?weeks=26&detail=1");
  });
});

describe("ProjectSwitcher Dashboard entry", () => {
  it("shows Dashboard for a Staff project and calls onOpenDashboard", () => {
    const onOpenDashboard = vi.fn();
    render(<ProjectSwitcher projects={[PROJECT]} projectId="p1" onChange={() => {}} onOpenDashboard={onOpenDashboard} />);
    fireEvent.click(screen.getByRole("button", { name: /Dashboard/ }));
    expect(onOpenDashboard).toHaveBeenCalled();
  });
});
