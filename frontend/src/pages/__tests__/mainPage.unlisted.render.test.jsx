// @vitest-environment jsdom
// Managers' "RFIs in no view" check: read once per server view stamp (not on every rows
// response), and a failed check is a quiet line (plus a console warning), never silence.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/components/ColumnsPanel", () => ({ default: () => null }));
vi.mock("@/components/RFITable", () => ({ default: () => <div data-testid="rfi-table" /> }));

import MainPage from "../MainPage.jsx";
import { UNLISTED_FAILED_TEXT } from "@/lib/viewGroups";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-unlisted", name: "Main Hospital", status: "active", permissions: PERMS };
const VIEW = {
  id: "v1", name: "INC 1", visibility: "shared", position: 0, version: 1, canEdit: true, canEditBase: false,
  query: "", columns: [{ key: "title", label: "Title", enabled: true, order: 1, type: "string" }],
  filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
};
const LISTING = { mode: "conditions", canCreateShared: true, views: [VIEW] };
const ROWS = {
  view: "INC 1", viewId: "v1", items: [], review: [], rejected: [], counts: {}, warnings: [],
  group: "with_nya", groupCounts: { with_nya: 0, open_other: 0, closed: 0, all: 0 },
  notices: { goneFromAcc: 0, detailWaiting: 0, ungrouped: 0 }, viewStamp: "stamp-1",
};

function stubApi(unlisted) {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/views?")) return LISTING;
      if (path.startsWith("/fields")) return { projectId: "p-unlisted", version: 1, fields: [] };
      if (path === "/lookups") return {};
      if (path === "/coverage/unlisted") return unlisted();
      if (path.includes("/rows")) return { ...ROWS, generatedAt: new Date().toISOString() };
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

const unlistedCalls = (api) => api.get.mock.calls.filter(([p]) => p === "/coverage/unlisted").length;

describe("MainPage: RFIs outside views", () => {
  it("a failed check says so quietly and warns in the console", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    const api = stubApi(async () => {
      throw new Error("timeout");
    });
    renderPage(api);
    expect(await screen.findByText(UNLISTED_FAILED_TEXT, { exact: false })).toBeTruthy();
    expect(warn).toHaveBeenCalled();
  });

  it("reads it once per view stamp, whatever the rows responses", async () => {
    const api = stubApi(async () => ({ count: 0, rfis: [] }));
    renderPage(api);
    await waitFor(() => expect(unlistedCalls(api)).toBe(1));
    const rows = api.get.mock.calls.filter(([p]) => p.includes("/rows")).length;
    expect(rows).toBeGreaterThan(0);
    await new Promise((r) => setTimeout(r, 50));
    expect(unlistedCalls(api)).toBe(1);
  });
});
