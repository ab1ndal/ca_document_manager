// @vitest-environment jsdom
// MainPage when GET /fields fails with no cached catalog: the view's custom columns can't be
// shown, so the page says so (with Retry) instead of dropping them silently.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/components/ColumnsPanel", () => ({ default: () => null }));
vi.mock("@/components/RFITable", () => ({ default: () => <div data-testid="rfi-table" /> }));

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-fields", name: "Main Hospital", status: "active", permissions: PERMS };
const INC = "ba7a05f1-1111-4222-8333-944455556666";
const col = (key, label) => ({ key, label, enabled: true, order: 1, type: "string" });
const VIEW = {
  id: "v1", name: "INC 1", visibility: "shared", position: 0, version: 1, canEdit: true, canEditBase: false,
  query: "", columns: [col("title", "Title"), col(INC, "Increment")],
  filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
};
const LISTING = { mode: "conditions", canCreateShared: true, views: [VIEW] };
const CATALOG = {
  projectId: "p-fields", version: 1,
  fields: [
    { key: "title", origin: "builtin", type: "string", label: "Title", hidden: false },
    { key: INC, origin: "custom", type: "string", name: "Increment", hidden: false, options: [] },
  ],
};

function stubApi(fields) {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/views?")) return LISTING;
      if (path.startsWith("/fields")) return fields();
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

beforeEach(() => localStorage.clear());
afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

const TEXT = "Couldn't load this project's fields, so 1 custom column isn't shown.";

describe("MainPage without the field catalog", () => {
  it("says custom columns are left out, and Retry loads the fields", async () => {
    let fail = true;
    const api = stubApi(async () => {
      if (fail) throw new Error("down");
      return CATALOG;
    });
    renderPage(api);
    expect(await screen.findByText(TEXT)).toBeTruthy();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(screen.queryByText(TEXT)).toBeNull());
    expect(api.get.mock.calls.filter(([p]) => p.startsWith("/fields")).length).toBe(2);
  });

  it("says nothing when the fields load", async () => {
    const api = stubApi(async () => CATALOG);
    renderPage(api);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/fields?kind=rfi", expect.anything()));
    await waitFor(() => expect(screen.getByTestId("rfi-table")).toBeTruthy());
    expect(screen.queryByText(TEXT)).toBeNull();
  });
});
