// @vitest-environment jsdom
// MainPage's compact layout above the table (spec 2026-12-11-compact-layout-design.md): the
// account menu in the header, sync status in the title row, the table toggles in the Show row.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { NotFoundError } from "@/lib/api";

// The grid (AG Grid): the row ids it is given, or its empty message.
vi.mock("@/components/RFITable", () => ({
  default: (props) => (
    <div data-testid="rfi-table">{props.data?.length ? props.data.map((r) => r.id).join(",") : props.emptyMessage}</div>
  ),
}));

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-compact", name: "Main Hospital", status: "active", permissions: PERMS };
const col = (key, label) => ({ key, label, enabled: true, order: 1, type: "string" });
const VIEW = (id, name, position) => ({
  id, name, visibility: "shared", position, version: 1, canEdit: true, canEditBase: false,
  query: "", columns: [col("title", "Title")], filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
});
const listing = { mode: "conditions", canCreateShared: true, views: [VIEW("v3", "INC 3", 0), VIEW("v5", "INC 5", 1)] };
const ROWS = [
  { id: "r1", customIdentifier: "00001", title: "A", newState: "new", flags: ["hot"] },
  { id: "r2", customIdentifier: "00002", title: "B", newState: "updated", flags: [] },
  { id: "r3", customIdentifier: "00003", title: "C", newState: null, flags: ["hot"] },
];
const FLAG_DEFS = [{ key: "hot", label: "Hot", color: "amber", active: true }];

function stubApi(rows = ROWS) {
  return {
    get: vi.fn(async (path) => {
      if (path.startsWith("/views?")) return listing;
      if (path.startsWith("/fields")) throw new NotFoundError({});
      if (path === "/lookups") return {};
      return { items: rows, review: [], rejected: [], counts: {}, flagDefs: FLAG_DEFS };
    }),
    post: vi.fn(async () => ({ done: true, changed: 0 })),
    put: vi.fn(async () => ({})),
  };
}

const ME = { name: "Jo Park", upn: "jo@example.com", oid: "u1" };
const renderPage = (api) =>
  render(
    <MainPage
      api={api}
      me={ME}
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

const shown = () => screen.getByTestId("rfi-table").textContent;

async function open(api, view = "v3") {
  window.history.replaceState({}, "", `/?view=${view}`);
  renderPage(api);
  await waitFor(() => expect(shown()).toContain("r1"));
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

describe("MainPage compact layout", () => {
  it("the header has an account menu with the user's name and Sign out, no loose name or button", async () => {
    await open(stubApi());
    const header = document.querySelector("header");
    expect(within(header).queryByRole("button", { name: "Sign out" })).toBeNull();
    expect(within(header).queryByText("Jo Park")).toBeNull();
    fireEvent.keyDown(within(header).getByRole("button", { name: "Account: Jo Park" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByText("Jo Park")).toBeTruthy();
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeTruthy();
  });

  it("sync status (Sync now) sits in the title row, next to the view's actions", async () => {
    await open(stubApi());
    const title = screen.getByTestId("results-title-row");
    expect(within(title).getByRole("button", { name: "Sync now" })).toBeTruthy();
    expect(within(title).getByRole("button", { name: /Refresh/ })).toBeTruthy();
    expect(within(screen.getByTestId("results-show-row")).queryByRole("button", { name: "Sync now" })).toBeNull();
  });

  it("the Only new and updated toggle sits in the Show row", async () => {
    await open(stubApi());
    const row = screen.getByTestId("results-show-row");
    const toggle = within(row).getByRole("button", { name: /^Only new and updated/ });
    expect(toggle.textContent).toBe("Only new and updated (2)");
    fireEvent.click(toggle);
    expect(shown()).toBe("r1,r2");
  });
});
