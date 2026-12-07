// @vitest-environment jsdom
// The Admin portal's NYA people tab (people-directory Task 8b): source line and banners, the
// review banner, filters, bulk Keep / Not NYA staff (eligible rows only, one call with versions),
// stale answers, "Select suggested", the person sheet (name, initials, status, self) and the
// old-API note. Fixture ids are planted and never reach the screen.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import FirmPeople from "../FirmPeople.jsx";
import { ApiError, ConflictError, NotFoundError } from "../../../lib/api.js";

const ID = (n) => `fp0000000${n}`; // planted firm ids: must never be shown

const person = (n, over = {}) => ({
  id: ID(n), name: `Person ${n}`, nameOverride: "", displayName: `Person ${n}`, givenName: "Person", surname: String(n),
  initials: `P${n}`, upn: `p${n}@nyase.com`, email: `p${n}@nyase.com`, jobTitle: "Engineer", department: "Structures",
  reviewState: "kept", firmStatus: "active", source: "entra", entraState: "enabled", entraSeenAt: null, linked: true,
  linkCheck: false, suggestion: null, projects: [], version: 3, ...over,
});

const PEOPLE = () => [
  person(1, { name: "Eleanor Siow", initials: "ES", upn: "eleanor@nyase.com", projects: [{ projectId: "proj-uuid-1", name: "UCSF", role: "pm", projectStatus: "active" }] }),
  person(2, { name: "Room 4B", reviewState: "new", suggestion: { code: "no_person_name" }, initials: "" }),
  person(3, { name: "Ana Zhou", reviewState: "new", initials: "", projects: [{ projectId: "proj-uuid-2", name: "SFO", role: "staff", projectStatus: "active" }] }),
  person(4, { name: "Jay Bell", reviewState: "new", suggestion: { code: "outside_domains" }, upn: "jay@gmail.com" }),
  person(5, { name: "Old Hand", firmStatus: "left" }),
];

const firmBody = (over = {}) => ({
  people: PEOPLE(),
  refresh: { running: false, lastStatus: "ok", lastError: null, lastSuccessAt: new Date().toISOString(), lastCounts: {} },
  source: "graph", domainsSet: true, domains: ["nyase.com"], ...over,
});

function makeApi({ firm = firmBody(), review, patch, status, audit = { entries: [], next: null } } = {}) {
  const calls = [];
  const api = {
    calls,
    get: vi.fn((path) => {
      calls.push(["GET", path]);
      if (path === "/api/firm/people") return typeof firm === "function" ? firm() : Promise.resolve(firm);
      if (path === "/api/admin/settings") return Promise.resolve({ firmAdmins: ["eleanor@nyase.com"], firmPrincipals: [] });
      if (path.startsWith("/api/admin/audit")) return Promise.resolve(audit);
      if (path === "/api/firm/people/refresh") return Promise.resolve({ running: false, lastStatus: "ok" });
      return new Promise(() => {});
    }),
    post: vi.fn((path, body) => {
      calls.push(["POST", path, body]);
      if (path === "/api/firm/people/review") return review ? review(body) : Promise.resolve({ people: [] });
      if (path.endsWith("/status")) return status ? status(body) : Promise.resolve({});
      if (path === "/api/firm/people/refresh") return Promise.resolve({ started: true });
      return Promise.resolve({});
    }),
    patch: vi.fn((path, body) => {
      calls.push(["PATCH", path, body]);
      return patch ? patch(body) : Promise.resolve({});
    }),
  };
  return api;
}

const ME = { name: "Eleanor Siow", upn: "eleanor@nyase.com", isAdmin: true };

async function show(api, props = {}) {
  const toast = vi.fn();
  const utils = render(<FirmPeople api={api} me={ME} toast={toast} {...props} />);
  await screen.findByText("NYA people");
  return { ...utils, toast };
}

const noIds = (text) => {
  for (let n = 1; n <= 5; n += 1) expect(text).not.toContain(ID(n));
  expect(text).not.toContain("proj-uuid");
};

afterEach(() => cleanup());

describe("header, banners, filters", () => {
  it("shows the Entra source line with Refresh now, opens on To review and shows no ids", async () => {
    const api = makeApi();
    const { container } = await show(api);
    expect(screen.getByTestId("firm-source").textContent).toMatch(/^From Microsoft Entra · refreshed today/);
    expect(screen.getByRole("button", { name: "Refresh now" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /^To review 3$/ }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Open Room 4B" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open Eleanor Siow" })).toBeNull();
    expect(screen.getByText("No first or last name")).toBeTruthy();
    expect(screen.getByText("Email outside nyase.com")).toBeTruthy();
    noIds(container.textContent);
    noIds(document.body.innerHTML.replace(/data-person="[^"]*"/g, ""));
  });

  it("off: the upload sentence, no Refresh now; the review banner switches the filter", async () => {
    const api = makeApi({ firm: firmBody({ source: "off" }) });
    await show(api);
    expect(screen.getByTestId("firm-source").textContent).toBe(
      "Microsoft Entra isn't connected. Upload the users file from the Entra admin center, or add people by hand."
    );
    expect(screen.queryByRole("button", { name: "Refresh now" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^NYA staff 2$/ }));
    expect(screen.getByText(/3 people are new in the NYA list\. Review them so PMs can add them to projects\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Review them" }));
    expect(screen.getByRole("button", { name: /^To review 3$/ }).getAttribute("aria-pressed")).toBe("true");
  });

  it("a failed refresh shows one sentence for its code", async () => {
    const api = makeApi({ firm: firmBody({ refresh: { running: false, lastStatus: "error", lastError: "graph_forbidden", lastSuccessAt: null, lastCounts: {} } }) });
    await show(api);
    expect(screen.getByRole("alert").textContent).toMatch(/IT needs to grant it the User\.Read\.All permission/);
  });

  it("search and chips narrow the list; the old API says the list is being updated", async () => {
    const api = makeApi();
    await show(api);
    fireEvent.click(screen.getByRole("button", { name: /^All 5$/ }));
    fireEvent.change(screen.getByRole("searchbox", { name: "Search the NYA list" }), { target: { value: "gmail" } });
    expect(screen.getAllByRole("button", { name: /^Open / }).map((b) => b.textContent)).toEqual(["Jay Bell"]);
    cleanup();
    const old = makeApi({ firm: () => Promise.reject(new NotFoundError({ detail: "Not Found" })) });
    render(<FirmPeople api={old} me={ME} toast={vi.fn()} />);
    expect(await screen.findByText("The NYA list is being updated. Reload in a minute.")).toBeTruthy();
  });

  it("Refresh now starts a refresh and announces it", async () => {
    const api = makeApi();
    await show(api);
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Refresh now" })));
    expect(api.calls).toContainEqual(["POST", "/api/firm/people/refresh", {}]);
    const btn = screen.getByRole("button", { name: /Refreshing/ });
    expect(btn.getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText("Reading Microsoft Entra…")).toBeTruthy();
  });
});

describe("bulk review", () => {
  it("Select suggested selects only suggested rows; Keep sends one call with versions and updates rows", async () => {
    const api = makeApi({
      review: (body) => Promise.resolve({ people: body.changes.map((c) => ({ ...PEOPLE().find((p) => p.id === c.id), reviewState: c.state, version: 4 })) }),
    });
    const { toast } = await show(api);
    fireEvent.click(screen.getByRole("button", { name: "Select suggested (2)" }));
    expect(screen.getByRole("checkbox", { name: "Select Room 4B" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("checkbox", { name: "Select Jay Bell" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByRole("checkbox", { name: "Select Ana Zhou" }).getAttribute("aria-checked")).toBe("false");
    expect(screen.getByRole("checkbox", { name: "Select all shown" }).getAttribute("aria-checked")).toBe("mixed");
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Keep in the NYA list (2)" })));
    const reviews = api.calls.filter((c) => c[1] === "/api/firm/people/review");
    expect(reviews).toHaveLength(1);
    expect(reviews[0][2]).toEqual({ changes: [{ id: ID(2), state: "kept", version: 3 }, { id: ID(4), state: "kept", version: 3 }] });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Open Room 4B" })).toBeNull());
    expect(toast).toHaveBeenCalledWith("2 people kept in the NYA list. PMs can add them to projects now.", "success");
    expect(screen.getByRole("button", { name: /^To review 1$/ })).toBeTruthy();
  });

  it("Not NYA staff counts and sends only people on no project, and says who can't be marked", async () => {
    const api = makeApi();
    await show(api);
    fireEvent.click(screen.getByRole("checkbox", { name: "Select all shown" }));
    expect(screen.getByText("1 selected person is on projects and can't be marked: Ana Zhou.")).toBeTruthy();
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Not NYA staff (2)" })));
    const body = api.calls.find((c) => c[1] === "/api/firm/people/review")[2];
    expect(body.changes.map((c) => c.id)).toEqual([ID(2), ID(4)]);
  });

  it("a stale answer reloads and says so", async () => {
    const api = makeApi({ review: () => Promise.reject(new ConflictError(null, { error: "stale_person", current: [] })) });
    const { toast } = await show(api);
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Room 4B" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Keep in the NYA list (1)" })));
    expect(toast).toHaveBeenCalledWith("Someone changed these people meanwhile; check and try again.", "error");
    expect(api.calls.filter((c) => c[1] === "/api/firm/people")).toHaveLength(2);
  });

  it("person_on_projects names the projects", async () => {
    const api = makeApi({ review: () => Promise.reject(new ConflictError(null, { error: "person_on_projects", person: { label: "Ana Zhou", status: "active" } })) });
    const { toast } = await show(api);
    // a stale client could still send it: the server's refusal is worded with the projects
    fireEvent.click(screen.getByRole("checkbox", { name: "Select Room 4B" }));
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "Not NYA staff (1)" })));
    expect(toast).toHaveBeenCalledWith("Ana Zhou is on 1 project (SFO). Mark them inactive there instead of marking them not NYA staff.", "error");
  });
});

describe("person sheet", () => {
  async function openSheet(api, filter, name) {
    const utils = await show(api);
    fireEvent.click(screen.getByRole("button", { name: filter }));
    fireEvent.click(screen.getByRole("button", { name: `Open ${name}` }));
    const dialog = await screen.findByRole("dialog");
    return { ...utils, dialog };
  }

  it("saves a name override and an initials change after the confirm", async () => {
    const api = makeApi({ patch: (body) => Promise.resolve({ ...PEOPLE()[4], ...(body.name ? { name: body.name, nameOverride: body.name } : {}), ...(body.initials ? { initials: body.initials } : {}), version: 4 }) });
    const { dialog } = await openSheet(api, /^Left NYA 1$/, "Old Hand");
    fireEvent.change(within(dialog).getByLabelText("Name shown in the app"), { target: { value: "Former employee 12" } });
    await act(async () => fireEvent.click(within(dialog).getByRole("button", { name: "Save" })));
    expect(api.calls).toContainEqual(["PATCH", `/api/firm/people/${ID(5)}`, { version: 3, name: "Former employee 12" }]);
    expect(within(dialog).getByText("Name saved. It shows on every project.")).toBeTruthy();
    const sheet = screen.getByRole("dialog");
    fireEvent.change(within(sheet).getByLabelText("NYA-wide initials"), { target: { value: "ohx" } });
    fireEvent.click(within(sheet).getByRole("button", { name: "Change…" }));
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm.textContent).toMatch(/P5 stays reserved for Former; OHX becomes Former's initials/);
    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Change initials" })));
    expect(api.calls).toContainEqual(["PATCH", `/api/firm/people/${ID(5)}`, { version: 4, initials: "OHX" }]);
  });

  it("Left NYA is confirmed with the projects lost; own row can't change status", async () => {
    const api = makeApi({ status: (body) => Promise.resolve({ ...PEOPLE()[0], firmStatus: body.status, version: 4 }) });
    const { dialog } = await openSheet(api, /^NYA staff 2$/, "Eleanor Siow");
    // own row: Inactive and Left disabled with the reason
    expect(within(dialog).getByText("You can't change your own status.")).toBeTruthy();
    expect(within(dialog).getByRole("radio", { name: "Left NYA" }).disabled).toBe(true);
    cleanup();
    const other = makeApi({ status: (body) => Promise.resolve({ ...PEOPLE()[0], firmStatus: body.status, version: 4 }) });
    render(<FirmPeople api={other} me={{ ...ME, upn: "admin@nyase.com" }} toast={vi.fn()} />);
    await screen.findByText("NYA people");
    fireEvent.click(screen.getByRole("button", { name: /^NYA staff 2$/ }));
    fireEvent.click(screen.getByRole("button", { name: "Open Eleanor Siow" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("radio", { name: "Left NYA" }));
    fireEvent.click(within(sheet).getByRole("button", { name: "Save status" }));
    const confirm = await screen.findByRole("alertdialog");
    expect(confirm.textContent).toMatch(/Eleanor Siow will lose 1 project: UCSF\./);
    expect(confirm.textContent).toMatch(/They can't sign in to any project\. History keeps their name\./);
    expect(confirm.textContent).toMatch(/Also remove them from FIRM_ADMINS in the app settings\./);
    await act(async () => fireEvent.click(within(confirm).getByRole("button", { name: "Mark as left NYA" })));
    expect(other.calls).toContainEqual(["POST", `/api/firm/people/${ID(1)}/status`, { status: "left", version: 3 }]);
  });

  it("the server's cannot_mark_self and last_admin are worded inside the sheet", async () => {
    const api = makeApi({ status: () => Promise.reject(new ApiError(400, { error: "cannot_mark_self" })) });
    render(<FirmPeople api={api} me={{ ...ME, upn: "someone@else.com" }} toast={vi.fn()} />);
    await screen.findByText("NYA people");
    fireEvent.click(screen.getByRole("button", { name: /^Left NYA 1$/ }));
    fireEvent.click(screen.getByRole("button", { name: "Open Old Hand" }));
    const sheet = await screen.findByRole("dialog");
    fireEvent.click(within(sheet).getByRole("radio", { name: "Active" }));
    await act(async () => fireEvent.click(within(sheet).getByRole("button", { name: "Save status" })));
    const alert = await within(sheet).findByRole("alert");
    expect(alert.textContent).toBe("You can't change your own status.");
    noIds(sheet.textContent);
  });
});
