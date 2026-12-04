// @vitest-environment jsdom
// MainPage → "Table columns": the panel opens on what the table shows right now (legacy: the
// increment picked in the sidebar; conditions mode: the open saved view), not on a default.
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
      data-conditions={String(!!props.conditions)}
      data-increment={props.increment ?? ""}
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
const CONFIGS = {
  "INC 1": { searchTerm: "", fields: [col("title", "Title")] },
  "INC 4": { searchTerm: "", fields: [col("status", "Status")] },
};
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
      if (path === "/config/increments") return CONFIGS;
      if (path.startsWith("/fields")) throw new NotFoundError({});
      if (path.startsWith("/rfis/attributes")) return [];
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
  it("legacy: opens on the increment picked in the sidebar", async () => {
    const api = stubApi({ listing: null });
    renderPage(api);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/config/increments", expect.anything()));

    // pick INC 4 in the sidebar's Increment select (Radix: keyboard open, Enter to pick)
    const trigger = screen.getByRole("combobox", { name: /Increment/ });
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const option = await screen.findByRole("option", { name: "INC 4" });
    option.focus();
    fireEvent.keyDown(option, { key: "Enter" });
    await waitFor(() => expect(trigger.textContent).toContain("INC 4"));

    fireEvent.click(screen.getByRole("button", { name: "Table columns" }));
    const panel = await screen.findByTestId("columns-panel");
    expect(panel.dataset.open).toBe("true");
    expect(panel.dataset.conditions).toBe("false");
    expect(panel.dataset.increment).toBe("INC 4");
  });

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
    expect(panel.dataset.conditions).toBe("true");
    expect(panel.dataset.view).toBe("v5");
  });
});
