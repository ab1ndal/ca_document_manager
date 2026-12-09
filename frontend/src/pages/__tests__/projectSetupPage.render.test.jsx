// @vitest-environment jsdom
// The setup page: the checklist shows while setting up (for those who manage the project) and
// ticks "Add a PM" / "Name the fields" from what the People and Fields sections load; the
// status sits at the bottom; `#fields` in the URL scrolls to the Fields section.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import ProjectSetupPage from "../ProjectSetupPage.jsx";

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

function stubApi({ members = [{ email: "pm@example.com", role: "pm" }], views = LISTING, post } = {}) {
  return {
    get: vi.fn(async (path) => {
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

describe("ProjectSetupPage checklist", () => {
  it("ticks steps from the page's data and enables Make project active", async () => {
    renderPage();
    const region = screen.getByRole("region", { name: "Set up this project" });
    await waitFor(() => expect(region.textContent).toMatch(/1 PM on the project/));
    await waitFor(() => expect(region.textContent).toMatch(/1 field holds values but has no name/));
    await waitFor(() => expect(region.textContent).toMatch(/1 view: All RFIs/));
    expect(region.textContent).toMatch(/5 of 5 done/);
    expect(within(region).getByRole("button", { name: "Make project active" }).disabled).toBe(false);
  });

  it("keeps it disabled without a PM", async () => {
    renderPage({ api: stubApi({ members: [{ email: "s@example.com", role: "staff" }] }) });
    const region = screen.getByRole("region", { name: "Set up this project" });
    await waitFor(() => expect(region.textContent).toMatch(/Add at least one person with the PM role/));
    expect(within(region).getByRole("button", { name: "Make project active" }).disabled).toBe(true);
  });

  it("is not shown for an active project, nor to a PM who can't manage the project", () => {
    renderPage({ project: project({ status: "active" }) });
    expect(screen.queryByRole("region", { name: "Set up this project" })).toBeNull();
    cleanup();
    renderPage({ project: project({ permissions: PM }) });
    expect(screen.queryByRole("region", { name: "Set up this project" })).toBeNull();
  });

  it("puts the checklist first, then the project status and (Admins) Delete project last", () => {
    const { container } = renderPage();
    const sections = [...container.querySelectorAll("main > section")];
    expect(sections[0].id).toBe("setup-checklist");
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

  it("says when the project still uses the old increment setup", async () => {
    renderPage({ api: stubApi({ views: { mode: "legacy", canCreateShared: false, views: [] } }) });
    const region = await screen.findByRole("region", { name: "Views" });
    await waitFor(() => expect(region.textContent).toMatch(/still uses the old increment setup/));
  });
});
