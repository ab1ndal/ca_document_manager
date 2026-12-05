// @vitest-environment jsdom
// MainPage → "Table columns": the panel opens on what the table shows right now (the open
// saved view), not on a default.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NotFoundError } from "@/lib/api";

// The panel itself is tested on its own; here only what MainPage hands it matters.
vi.mock("@/components/ColumnsPanel", () => ({
  default: (props) => (
    <div
      data-testid="columns-panel"
      data-open={String(props.open)}
      data-view={props.view?.id ?? ""}
    />
  ),
}));
// The grid (AG Grid) is not what this test is about.
vi.mock("@/components/RFITable", () => ({ default: () => <div data-testid="rfi-table" /> }));

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-cols", name: "Main Hospital", status: "active", permissions: PERMS };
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

function renderPage(api) {
  return render(
    <MainPage
      api={api}
      me={{ name: "Jo", upn: "jo@example.com" }}
      project={project}
      projects={[project]}
      onSelectProject={() => {}}
      onShowProjects={() => {}}
      onOpenSetup={() => {}}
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
  window.HTMLElement.prototype.hasPointerCapture ??= () => false;
  window.HTMLElement.prototype.releasePointerCapture ??= () => {};
});
afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

describe("MainPage Table columns", () => {
  it("conditions mode: opens on the saved view shown in the table", async () => {
    window.history.replaceState({}, "", "/?view=v5");
    const listing = { mode: "conditions", canCreateShared: true, views: [VIEW("v3", "INC 3", 0), VIEW("v5", "INC 5", 1)] };
    const api = stubApi({ listing });
    renderPage(api);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/views?kind=rfi", expect.anything()));
    await act(() => Promise.resolve());

    fireEvent.click(await screen.findByRole("button", { name: "Table columns" }));
    const panel = await screen.findByTestId("columns-panel");
    expect(panel.dataset.open).toBe("true");
    expect(panel.dataset.view).toBe("v5");
  });
});
