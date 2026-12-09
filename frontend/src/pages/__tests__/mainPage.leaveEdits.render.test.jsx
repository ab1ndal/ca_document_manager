// @vitest-environment jsdom
// MainPage: an NYA change that didn't save asks before a view switch drops it (Stay keeps the
// view, Discard and switch opens the other one).
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ApiError, NotFoundError } from "@/lib/api";

const HOT = { id: "hot", key: "nya:hot", itemKind: "rfi", name: "Hot", type: "text", scope: "view", viewId: "v3", version: 1, archivedAt: null, options: null };

// The grid: one button that "types" into the first row's NYA cell, as AG Grid's edit request does.
vi.mock("@/components/RFITable", () => ({
  default: (props) => (
    <button
      type="button"
      onClick={() => props.onEditInternal(props.rows?.[0] ?? { id: "r1" }, props.fields.find((f) => f.internal)?.internal, "typed")}
    >
      Type in NYA cell
    </button>
  ),
}));
// The view picker (a Radix select) is replaced by one button per view.
vi.mock("@/components/filters/FiltersPanel", () => ({
  default: (props) => (
    <div>
      {props.views?.flatMap((g) => g.views ?? [g]).map((view) => (
        <button key={view.id} type="button" onClick={() => props.onViewChange(view.id)}>
          {`Open ${view.name}`}
        </button>
      ))}
    </div>
  ),
}));

// Table columns: only which view MainPage hands it, and its link to Edit views.
vi.mock("@/components/ColumnsPanel", () => ({
  default: (props) => (
    <div data-testid="columns-panel" data-open={String(props.open)} data-view={props.view?.id ?? ""}>
      {props.open ? <button type="button" onClick={props.onMore}>More view settings</button> : null}
    </div>
  ),
}));

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings", "edit_internal"];
const project = { id: "p-leave", name: "Main Hospital", status: "active", permissions: PERMS };
const VIEW = (id, name, position, columns) => ({
  id, name, visibility: "shared", position, version: 1, canEdit: true, canEditBase: false,
  query: "", columns, filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
});
const listing = {
  mode: "conditions",
  canCreateShared: true,
  views: [
    VIEW("v3", "INC 3", 0, [{ key: "title", label: "Title", enabled: true, order: 1, type: "string" }, { key: "nya:hot", enabled: true, order: 2 }]),
    VIEW("v5", "INC 5", 1, [{ key: "title", label: "Title", enabled: true, order: 1, type: "string" }]),
  ],
};

function stubApi() {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/views?")) return listing;
      if (path.startsWith("/fields")) return { projectId: "p-leave", version: 1, fields: [{ key: "title", origin: "builtin", name: "Title", hidden: false }] };
      if (path.startsWith("/internal-columns")) return { columns: [HOT] };
      if (path === "/lookups") return {};
      return {
        items: [{ id: "r1", customIdentifier: "05221", title: "Slab", "nya:hot": null }],
        review: [], rejected: [], counts: {}, internalStamp: "s1",
      };
    }),
    post: vi.fn(async () => ({ done: true, changed: 0, internalStamp: "s1" })),
    put: vi.fn(async () => {
      throw new ApiError(500, { error: "boom" });
    }),
  };
}

const renderPage = (api) =>
  render(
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

const viewLoads = (api, id) => api.get.mock.calls.filter(([p]) => p.startsWith(`/views/${id}/`)).length;

async function failAnEdit(api) {
  window.history.replaceState({}, "", "/?view=v3");
  renderPage(api);
  await waitFor(() => expect(viewLoads(api, "v3")).toBeGreaterThan(0));
  await act(() => Promise.resolve());
  fireEvent.click(await screen.findByRole("button", { name: "Type in NYA cell" }));
  await waitFor(() => expect(api.put).toHaveBeenCalled());
  await act(() => Promise.resolve());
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

describe("MainPage leave prompt for NYA changes", () => {
  it("Stay keeps the view and its unsaved change", async () => {
    const api = stubApi();
    await failAnEdit(api);
    fireEvent.click(screen.getByRole("button", { name: "Open INC 5" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("1 change not saved");
    expect(dialog.textContent).toContain("Switching to INC 5 discards it.");
    fireEvent.click(screen.getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(viewLoads(api, "v5")).toBe(0);
  });

  it("Discard and switch opens the other view", async () => {
    const api = stubApi();
    await failAnEdit(api);
    fireEvent.click(screen.getByRole("button", { name: "Open INC 5" }));
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByRole("button", { name: "Discard and switch" }));
    await waitFor(() => expect(viewLoads(api, "v5")).toBeGreaterThan(0));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("Edit views -> Open Table columns with an unsaved NYA change", () => {
  async function toEditViewsOnInc5(api) {
    await failAnEdit(api);
    fireEvent.click(screen.getByRole("button", { name: "Table columns" }));
    fireEvent.click(await screen.findByRole("button", { name: "More view settings" }));
    expect(await screen.findByRole("heading", { name: "Edit views" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /INC 5/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Open Table columns" }));
  }

  it("asks while Edit views is still open; Stay keeps Edit views and the change", async () => {
    const api = stubApi();
    await toEditViewsOnInc5(api);
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("Switching to INC 5 discards it.");
    expect(screen.getByRole("heading", { name: "Edit views", hidden: true })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Stay" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Stay" })).toBeNull());
    expect(screen.getByRole("heading", { name: "Edit views" })).toBeTruthy();
    expect(viewLoads(api, "v5")).toBe(0);
  });

  it("Discard and switch leaves Edit views with Table columns open on the view now shown", async () => {
    const api = stubApi();
    await toEditViewsOnInc5(api);
    fireEvent.click(await screen.findByRole("button", { name: "Discard and switch" }));
    await waitFor(() => expect(screen.queryByRole("heading", { name: "Edit views" })).toBeNull());
    await waitFor(() => expect(viewLoads(api, "v5")).toBeGreaterThan(0));
    const panel = await screen.findByTestId("columns-panel");
    expect(panel.dataset.open).toBe("true");
    expect(panel.dataset.view).toBe("v5");
  });
});
