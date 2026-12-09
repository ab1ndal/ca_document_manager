// @vitest-environment jsdom
// The setup page: the setup rail's steps show while setting up (for those who manage the
// project) and tick "Add a PM" / "Name the fields" from what the People and Fields sections
// load; "On this page" lists the sections shown; the status sits at the bottom; `#fields` in
// the URL scrolls to the Fields section.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import ProjectSetupPage from "../ProjectSetupPage.jsx";

// Log formats stands in for a section that renders nothing until its own data says so:
// `logFormats.hidden` at mount, `logFormats.show()` later (no page re-render).
const logFormats = { hidden: false, show: null };
vi.mock("@/components/setup/LogLayoutsSection", async () => {
  const { useEffect, useState } = await import("react");
  return {
    default: function LogLayoutsStub() {
      const [hidden, setHidden] = useState(logFormats.hidden);
      useEffect(() => {
        logFormats.show = () => setHidden(false);
      }, []);
      return hidden ? null : <section id="log-formats">Log formats</section>;
    },
  };
});

const ADMIN = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings", "connect", "manage_project"];
const PM = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];

const project = (over = {}) => ({
  id: "p1",
  name: "Main Hospital",
  status: "setup",
  permissions: ADMIN,
  connection: { connected: true, accountName: "Jo Doe", accountEmail: "jo@example.com" },
  platformProject: { name: "Main Hospital ACC" },
  sync: { lastIncrementalSuccessAt: "2026-12-03T18:00:00+00:00", lastFullSuccessAt: null },
  ...over,
});

const catalog = {
  projectId: "p1",
  version: 1,
  fields: [
    { key: "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f", origin: "custom", name: null, valueKind: "text", hidden: false, usage: { rfis: 4, examples: ["0101"] }, options: [] },
  ],
};

const ALL_RFIS = { id: "all-rfis-a1b2c3", name: "All RFIs", visibility: "shared", position: 0, version: 1, hasReview: false };
const LISTING = { mode: "conditions", canCreateShared: true, views: [ALL_RFIS], notices: [] };

function stubApi({ members = [{ email: "pm@example.com", role: "pm" }], views = LISTING, post, reviewTime } = {}) {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/settings/review-days")) {
        if (!reviewTime) throw new Error("no review time route");
        return reviewTime;
      }
      if (path.startsWith("/views")) {
        if (views instanceof Error) throw views;
        return typeof views === "function" ? views() : views;
      }
      if (path === "/settings/tags") return { version: 0, value: [] };
      if (path === "/connection") return { connected: true, accountName: "Jo Doe", lastSyncAt: null };
      if (path === "/members") return { members };
      if (path === "/people") {
        const people = members.map((m, i) => ({ id: `p${i}`, kind: "staff", name: m.email, initials: "", role: m.role, status: "active", email: m.email, memberEmail: m.email, version: 1, initialsHistory: [] }));
        return { people, canSeeInactive: true, canManage: true };
      }
      if (path.startsWith("/fields")) return catalog;
      throw new Error(`unexpected ${path}`);
    }),
    patch: vi.fn(),
    post: post || vi.fn(),
  };
}

function renderPage(props = {}) {
  const p = props.project || project();
  return render(
    <ProjectSetupPage
      api={props.api || stubApi()}
      me={{ name: "Jo", upn: "jo@example.com", isAdmin: true }}
      project={p}
      projects={[p]}
      onSelectProject={() => {}}
      onShowProjects={() => {}}
      onBack={() => {}}
      onProjectChanged={vi.fn().mockResolvedValue(p)}
      onLogout={() => {}}
      {...props}
    />
  );
}

let scrolled;
beforeEach(() => {
  scrolled = [];
  Element.prototype.scrollIntoView = function scrollIntoView() {
    scrolled.push(this.id);
  };
});
afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

describe("ProjectSetupPage setup rail", () => {
  const rail = () => screen.getByRole("navigation", { name: "Project setup" });

  it("ticks steps from the page's data; steps the server doesn't answer yet stay checking", async () => {
    renderPage();
    await waitFor(() => expect(rail().textContent).toMatch(/1 PM on the project/));
    await waitFor(() => expect(rail().textContent).toMatch(/1 field holds values but has no name/));
    await waitFor(() => expect(rail().textContent).toMatch(/1 view: All RFIs/));
    // connect, platform, PM, first sync, views done; ACC check and review time not answered yet
    expect(rail().textContent).toMatch(/5 of 7 done/);
    expect(within(rail()).getByRole("button", { name: "Make project active" }).disabled).toBe(true);
  });

  it("ticks the ACC check and the review time from the page's data, then allows activation", async () => {
    const api = stubApi({ reviewTime: { days: 5, unit: "business", saved: true } });
    renderPage({ api, project: project({ itemKinds: ["rfi"], itemKindChecks: { rfi: { ok: true, code: null, at: "2026-12-08T10:00:00Z" } } }) });
    await waitFor(() => expect(rail().textContent).toMatch(/7 of 7 done/));
    expect(rail().textContent).toMatch(/5 business days/);
    expect(rail().textContent).not.toMatch(/Import the ACC export/); // no import data: no step
    expect(within(rail()).getByRole("button", { name: "Make project active" }).disabled).toBe(false);
  });

  it("an unsaved review time and an unchecked type keep activation off", async () => {
    const api = stubApi({ reviewTime: { days: 7, unit: "calendar", saved: false } });
    renderPage({ api, project: project({ itemKinds: ["rfi"], itemKindChecks: { rfi: null } }) });
    await waitFor(() => expect(rail().textContent).toMatch(/Not set yet \(using 7 calendar days\)/));
    expect(rail().textContent).toMatch(/ACC access not checked yet/);
    expect(within(rail()).getByRole("button", { name: "Make project active" }).disabled).toBe(true);
  });

  it("keeps the PM step open without a PM", async () => {
    renderPage({ api: stubApi({ members: [{ email: "s@example.com", role: "staff" }] }) });
    await waitFor(() => expect(rail().textContent).toMatch(/Add at least one person with the PM role/));
  });

  it("reads the views of every enabled document type", async () => {
    const api = stubApi();
    renderPage({ api, project: project({ itemKinds: ["rfi", "submittal"] }) });
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/views?kind=submittal", expect.anything()));
  });

  it("after setup, or for a PM: no steps, only On this page", () => {
    renderPage({ project: project({ status: "active" }) });
    expect(within(rail()).queryByRole("progressbar")).toBeNull();
    expect(within(rail()).getByText("On this page")).toBeTruthy();
    cleanup();
    renderPage({ project: project({ permissions: PM }) });
    expect(within(rail()).queryByRole("button", { name: "Make project active" })).toBeNull();
  });

  it("lists only the sections the page shows, each a real target", () => {
    renderPage();
    const nav = within(rail()).getByText("On this page").parentElement;
    const ids = within(nav).getAllByRole("link").map((a) => a.getAttribute("href").slice(1));
    expect(ids).toContain("details");
    expect(ids).toContain("delete-project");
    expect(ids).not.toContain("highlights"); // no onOpenHighlights here
    for (const id of ids) expect(document.getElementById(id), id).toBeTruthy();
  });

  it("lists a section only while it is rendered, also when it shows up on its own", async () => {
    const ids = () =>
      within(within(rail()).getByText("On this page").parentElement)
        .getAllByRole("link")
        .map((a) => a.getAttribute("href").slice(1));
    logFormats.hidden = true;
    try {
      renderPage();
      expect(ids()).toContain("fields");
      expect(ids()).not.toContain("log-formats"); // allowed, but it rendered nothing
      act(() => logFormats.show());
      await waitFor(() => expect(ids()).toContain("log-formats"));
    } finally {
      logFormats.hidden = false;
    }
  });

  it("the RFI-only settings (scope / received / tags) show only while RFIs are on", () => {
    const ids = () =>
      within(within(rail()).getByText("On this page").parentElement)
        .getAllByRole("link")
        .map((a) => a.getAttribute("href").slice(1));
    renderPage();
    expect(ids()).toContain("rules");
    cleanup();
    renderPage({ project: project({ itemKinds: ["submittal"] }) });
    expect(ids()).not.toContain("rules");
    expect(document.getElementById("rules")).toBeNull();
  });

  it("shows no RFIs / Submittals switcher (it lives on the CA log only)", () => {
    renderPage({ project: project({ itemKinds: ["rfi", "submittal"] }) });
    expect(screen.queryByRole("navigation", { name: "Document type" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Submittals" })).toBeNull();
  });

  it("per-kind sections carry their own RFIs / Submittals switch; one kind on = none", async () => {
    const api = stubApi();
    renderPage({ api, project: project({ itemKinds: ["rfi", "submittal"] }) });
    const views = document.getElementById("views");
    const group = within(views).getByRole("group", { name: "Document type" });
    expect(within(group).getByRole("button", { name: "RFIs" }).getAttribute("aria-pressed")).toBe("true");
    act(() => within(group).getByRole("button", { name: "Submittals" }).click());
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/views?kind=submittal", expect.anything()));
    // the other sections keep their own kind
    const fields = document.getElementById("fields");
    if (fields) expect(within(fields).getByRole("button", { name: "RFIs" }).getAttribute("aria-pressed")).toBe("true");
    cleanup();
    renderPage({ project: project({ itemKinds: ["rfi"] }) });
    expect(screen.queryByRole("group", { name: "Document type" })).toBeNull();
  });

  it("a Views choice whose kind is turned off falls back to an enabled kind for the listing too", async () => {
    const ALL_SUBS = { ...ALL_RFIS, id: "all-subs-d4e5f6", name: "All submittals" };
    const api = stubApi();
    const base = api.get.getMockImplementation();
    api.get.mockImplementation(async (path, opts) =>
      path.startsWith("/views?kind=submittal") ? { ...LISTING, views: [ALL_SUBS] } : base(path, opts)
    );
    const props = { api, project: project({ status: "active", itemKinds: ["rfi", "submittal"] }) };
    const { rerender } = renderPage(props);
    const views = document.getElementById("views");
    const group = within(views).getByRole("group", { name: "Document type" });
    act(() => within(group).getByRole("button", { name: "Submittals" }).click());
    await waitFor(() => expect(document.getElementById("views").textContent).toMatch(/All submittals/));
    // Submittals turned off under Document types: the section and its listing are the RFIs'
    const rfiOnly = project({ status: "active", itemKinds: ["rfi"] });
    rerender(
      <ProjectSetupPage
        api={api}
        me={{ name: "Jo", upn: "jo@example.com", isAdmin: true }}
        project={rfiOnly}
        projects={[rfiOnly]}
        onSelectProject={() => {}}
        onShowProjects={() => {}}
        onBack={() => {}}
        onProjectChanged={vi.fn().mockResolvedValue(rfiOnly)}
        onLogout={() => {}}
      />
    );
    await waitFor(() => expect(document.getElementById("views").textContent).toMatch(/All RFIs/));
    expect(document.getElementById("views").textContent).not.toMatch(/All submittals/);
    const viewCalls = api.get.mock.calls.map(([path]) => path).filter((path) => path.startsWith("/views?"));
    expect(viewCalls.at(-1)).toBe("/views?kind=rfi");
  });

  it("an unknown source: no ACC section, said in words", () => {
    renderPage({ project: project({ source: "procore" }) });
    const region = screen.getByRole("region", { name: "Source" });
    expect(region.textContent).toMatch(/This project's source isn't supported by this version of the app/);
    expect(screen.queryByRole("region", { name: "ACC" })).toBeNull();
    expect(within(rail()).queryByRole("link", { name: /Connect ACC/ })).toBeNull();
  });

  it("puts Details first, then the project status and (Admins) Delete project last", () => {
    const { container } = renderPage();
    const sections = [...container.querySelectorAll("main > section")];
    expect(sections[0].id).toBe("details");
    expect(sections.at(-2).id).toBe("project-status");
    expect(sections.at(-1).id).toBe("delete-project");
  });
});

describe("ProjectSetupPage hash", () => {
  it("scrolls to the Fields section when opened with #fields", async () => {
    window.history.replaceState({}, "", "/?page=setup#fields");
    renderPage();
    await waitFor(() => expect(scrolled).toContain("fields"));
    expect(document.activeElement?.id).toBe("fields");
  });

  it("clears the hash once used, so a later visit to setup doesn't jump to Fields", async () => {
    window.history.replaceState({ keep: 1 }, "", "/?project=p1&page=setup#fields");
    renderPage();
    await waitFor(() => expect(scrolled).toContain("fields"));
    expect(window.location.hash).toBe("");
    expect(window.location.search).toBe("?project=p1&page=setup");
    expect(window.history.state).toEqual({ keep: 1 });
  });
});

describe("ProjectSetupPage views", () => {
  it("lists the shared views with Edit views, and no starters", async () => {
    const onEditViews = vi.fn();
    renderPage({ onEditViews, project: project({ status: "active" }) });
    const region = await screen.findByRole("region", { name: "Views" });
    await waitFor(() => expect(region.textContent).toMatch(/All RFIs/));
    expect(within(region).queryByRole("button", { name: "Create this" })).toBeNull();
    within(region).getByRole("button", { name: /Edit views/ }).click();
    expect(onEditViews).toHaveBeenCalled();
  });

  it("offers the starters while there are none and creates All RFIs", async () => {
    let listing = { ...LISTING, views: [] };
    const post = vi.fn(async () => {
      listing = LISTING;
      return { views: [ALL_RFIS], notices: [] };
    });
    renderPage({ api: stubApi({ views: () => listing, post }), project: project({ sync: {} }) });
    const region = await screen.findByRole("region", { name: "Views" });
    const buttons = await within(region).findAllByRole("button", { name: "Create this" });
    expect(buttons).toHaveLength(2);
    expect(buttons[1].disabled).toBe(true); // no first sync yet
    expect(region.textContent).toMatch(/Run the first sync before creating project views/);
    buttons[0].click();
    await waitFor(() => expect(post).toHaveBeenCalledWith("/views/starter", { preset: "all" }, expect.anything()));
    await waitFor(() => expect(within(region).queryByRole("button", { name: "Create this" })).toBeNull());
  });

  it("says when the project still uses the old view setup", async () => {
    renderPage({ api: stubApi({ views: { mode: "legacy", canCreateShared: false, views: [] } }) });
    const region = await screen.findByRole("region", { name: "Views" });
    await waitFor(() => expect(region.textContent).toMatch(/still uses the old view setup/));
  });
});
