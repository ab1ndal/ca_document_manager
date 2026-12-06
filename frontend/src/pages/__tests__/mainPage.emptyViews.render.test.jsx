// @vitest-environment jsdom
// MainPage with no views yet (conditions mode): the "No views yet" state, and `?edit=views`
// opening the views editor once.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NotFoundError } from "@/lib/api";
import { saveCachedViews } from "@/lib/views";

vi.mock("@/components/ColumnsPanel", () => ({ default: () => null }));
vi.mock("@/components/RFITable", () => ({ default: () => <div data-testid="rfi-table" /> }));
vi.mock("@/components/ConfigTab", () => ({
  default: ({ viewsListing }) => (
    <div data-testid="config-tab">{(viewsListing?.views || []).map((v) => v.name).join(",")}</div>
  ),
}));

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-empty", name: "Main Hospital", status: "active", permissions: PERMS };
const col = (key, label) => ({ key, label, enabled: true, order: 1, type: "string" });
const VIEW = (id, name, position) => ({
  id, name, visibility: "shared", position, version: 1, canEdit: true, canEditBase: false,
  query: "", columns: [col("title", "Title")], filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
});

function stubApi({ listing }) {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/views?")) {
        if (!listing) throw new NotFoundError({});
        return listing;
      }
      if (path.startsWith("/fields")) throw new NotFoundError({});
      if (path === "/lookups") return {};
      return { rfis: [], items: [], review: [], rejected: [], counts: {} };
    }),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
}

function renderPage(api, { perms = PERMS, onOpenSetup = () => {}, initialEdit = null, onInitialEditDone, status = "active" } = {}) {
  const p = { ...project, permissions: perms, status };
  return render(
    <MainPage
      api={api}
      me={{ name: "Jo", upn: "jo@example.com" }}
      project={p}
      projects={[p]}
      onSelectProject={() => {}}
      onShowProjects={() => {}}
      onOpenSetup={onOpenSetup}
      initialEdit={initialEdit}
      onInitialEditDone={onInitialEditDone}
      onOpenHighlights={() => {}}
      onNewProject={() => {}}
      onProjectGone={() => {}}
      onLogout={() => {}}
    />
  );
}

beforeEach(() => {
  localStorage.clear();
  window.HTMLElement.prototype.scrollIntoView ??= () => {};
});
afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

const EMPTY = { mode: "conditions", canCreateShared: true, views: [] };

describe("MainPage with no views", () => {
  it("shows No views yet with the setup button for a PM", async () => {
    const onOpenSetup = vi.fn();
    renderPage(stubApi({ listing: EMPTY }), { onOpenSetup });
    expect(await screen.findByText("No views yet")).toBeTruthy();
    expect(screen.getByText("Create the first views in Project setup.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open project setup" }));
    expect(onOpenSetup).toHaveBeenCalled();
  });

  it("tells Staff who sets the views up, with no button", async () => {
    renderPage(stubApi({ listing: EMPTY }), { perms: ["view", "export", "decide"] });
    expect(await screen.findByText("A PM or admin sets up this project's views.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open project setup" })).toBeNull();
  });

  it("does not show it when the project has views", async () => {
    const api = stubApi({ listing: { ...EMPTY, views: [VIEW("v1", "INC 1", 0)] } });
    renderPage(api);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/views?kind=rfi", expect.anything()));
    await waitFor(() => expect(screen.queryByText("No views yet")).toBeNull());
  });

  it("?edit=views opens the views editor once and leaves the URL", async () => {
    window.history.replaceState({}, "", "/?project=p-empty&edit=views");
    const done = vi.fn();
    renderPage(stubApi({ listing: EMPTY }), { onInitialEditDone: done });
    expect(await screen.findByTestId("config-tab")).toBeTruthy();
    expect(window.location.search).toBe("?project=p-empty");
    expect(done).toHaveBeenCalledTimes(1);
  });

  it("?edit=views without edit_rules opens nothing", async () => {
    window.history.replaceState({}, "", "/?edit=views");
    renderPage(stubApi({ listing: EMPTY }), { perms: ["view"] });
    expect(await screen.findByText("No views yet")).toBeTruthy();
    expect(screen.queryByTestId("config-tab")).toBeNull();
    expect(window.location.search).toBe("");
  });

  it("the editor waits for a fresh listing, never the cached one", async () => {
    saveCachedViews("p-empty", { ...EMPTY, views: [VIEW("old", "Old view", 0)] });
    let answer;
    const api = stubApi({ listing: EMPTY });
    const base = api.get.getMockImplementation();
    api.get.mockImplementation((path, opts) =>
      path.startsWith("/views?") ? new Promise((resolve) => { answer = resolve; }) : base(path, opts)
    );
    renderPage(api, { initialEdit: "views" });
    expect(await screen.findByLabelText("Loading the views")).toBeTruthy();
    expect(screen.queryByTestId("config-tab")).toBeNull();
    answer({ ...EMPTY, views: [VIEW("v1", "INC 1", 0)] });
    expect((await screen.findByTestId("config-tab")).textContent).toBe("INC 1");
  });

  it("a failed listing offers Retry instead of the editor", async () => {
    const api = stubApi({ listing: null }); // 404
    api.get.mockImplementation(async (path) => {
      if (path.startsWith("/views?")) throw new Error("down");
      if (path.startsWith("/fields")) throw new NotFoundError({});
      return {};
    });
    renderPage(api, { initialEdit: "views" });
    expect(await screen.findByRole("button", { name: "Retry" })).toBeTruthy();
    expect(screen.queryByTestId("config-tab")).toBeNull();
  });

  it("Edit views during setup opens the editor, not the setup-incomplete page", async () => {
    renderPage(stubApi({ listing: { ...EMPTY, views: [VIEW("v1", "INC 1", 0)] } }),
      { initialEdit: "views", status: "setup" });
    expect((await screen.findByTestId("config-tab")).textContent).toBe("INC 1");
    expect(screen.queryByText(/Setup incomplete/)).toBeNull();
  });
});
