// @vitest-environment jsdom
// Reopened RFIs whose new round the ACC log has not confirmed yet: the group payload's
// `roundsUnconfirmed` is a notice for everyone on the view, not only managers.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/components/ColumnsPanel", () => ({ default: () => null }));
vi.mock("@/components/RFITable", () => ({ default: () => <div data-testid="rfi-table" /> }));

import MainPage from "../MainPage.jsx";

const project = { id: "p-rounds", name: "Main Hospital", status: "active", permissions: ["view"] };
const VIEW = {
  id: "v1", name: "INC 1", visibility: "shared", position: 0, version: 1, canEdit: false, canEditBase: false,
  query: "", columns: [{ key: "title", label: "Title", enabled: true, order: 1, type: "string" }],
  filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
};
const LISTING = { mode: "conditions", canCreateShared: false, views: [VIEW] };
const ROWS = {
  view: "INC 1", viewId: "v1", items: [], review: [], rejected: [], counts: {}, warnings: [],
  group: "with_nya", groupCounts: { with_nya: 0, open_other: 0, closed: 0, all: 0 },
  notices: {}, viewStamp: "stamp-1",
};

function stubApi(extra) {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/views?")) return LISTING;
      if (path.startsWith("/fields")) return { projectId: "p-rounds", version: 1, fields: [] };
      if (path === "/lookups") return {};
      if (path.includes("/rows")) return { ...ROWS, ...extra, generatedAt: new Date().toISOString() };
      return {};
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
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

describe("MainPage: reopened RFIs waiting for the ACC log", () => {
  it("a view-only member sees the count in words", async () => {
    renderPage(stubApi({ roundsUnconfirmed: 3 }));
    expect(
      await screen.findByText(
        "3 reopened RFIs are kept in With NYA now until their new round is confirmed from the ACC activity log.",
        { exact: false }
      )
    ).toBeTruthy();
  });

  it("no count, no notice", async () => {
    const api = stubApi({});
    renderPage(api);
    await screen.findByTestId("rfi-table").catch(() => null);
    expect(screen.queryByText(/reopened RFI/)).toBeNull();
  });
});
