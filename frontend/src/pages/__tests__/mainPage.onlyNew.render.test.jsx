// @vitest-environment jsdom
// MainPage → "Only new and updated": the toggle above the table keeps only the rows tagged New /
// Updated for this user (their `newState`), together with the highlight chips; its count, its
// empty message and its per-view memory.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NotFoundError } from "@/lib/api";
import { uiPrefKey } from "@/lib/uiPrefs";

// The grid (AG Grid): the row ids it is given, or its empty message.
vi.mock("@/components/RFITable", () => ({
  default: (props) => (
    <div data-testid="rfi-table">{props.data?.length ? props.data.map((r) => r.id).join(",") : props.emptyMessage}</div>
  ),
}));

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-new", name: "Main Hospital", status: "active", permissions: PERMS };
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

const ME = { name: "Jo", upn: "jo@example.com", oid: "u1" };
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
const toggle = () => screen.getByRole("button", { name: /^Only new and updated/ });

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

describe("MainPage Only new and updated", () => {
  it("keeps only New / Updated rows, with the count, and back again (a pressed toggle button)", async () => {
    await open(stubApi());
    expect(shown()).toBe("r1,r2,r3");
    expect(toggle().textContent).toBe("Only new and updated (2)");
    expect(toggle().getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(toggle());
    expect(shown()).toBe("r1,r2");
    expect(toggle().getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(toggle());
    expect(shown()).toBe("r1,r2,r3");
  });

  it("works with the highlight chips: the count and the rows follow the chip", async () => {
    await open(stubApi());
    fireEvent.click(screen.getByRole("button", { name: /^Hot/ }));
    expect(shown()).toBe("r1,r3");
    expect(toggle().textContent).toBe("Only new and updated (1)");
    fireEvent.click(toggle());
    expect(shown()).toBe("r1");
  });

  it("nothing new: says so (and how to see everything), the toggle stays to turn it off", async () => {
    localStorage.setItem(uiPrefKey("u1", "onlyNew:p-new:v3"), "1");
    const api = stubApi(ROWS.map((r) => ({ ...r, newState: null })));
    window.history.replaceState({}, "", "/?view=v3");
    renderPage(api);
    await waitFor(() => expect(shown()).toContain("Nothing new or updated for you in this view."));
    expect(shown()).toContain('Turn off "Only new and updated" to see all RFIs.');
    expect(toggle().getAttribute("aria-pressed")).toBe("true");
    expect(toggle().textContent).toBe("Only new and updated (0)");
    fireEvent.click(toggle());
    expect(shown()).toBe("r1,r2,r3");
    // off with nothing new: no toggle at all
    expect(screen.queryByRole("button", { name: /^Only new and updated/ })).toBeNull();
  });

  it("is remembered per user and view in this browser", async () => {
    await open(stubApi());
    fireEvent.click(toggle());
    expect(localStorage.getItem(uiPrefKey("u1", "onlyNew:p-new:v3"))).toBe("1");
    expect(localStorage.getItem(uiPrefKey("u1", "onlyNew:p-new:v5"))).toBeNull();
    cleanup();
    await open(stubApi(), "v5");
    expect(toggle().getAttribute("aria-pressed")).toBe("false");
    cleanup();
    window.history.replaceState({}, "", "/?view=v3");
    renderPage(stubApi());
    await waitFor(() => expect(shown()).toBe("r1,r2"));
    expect(toggle().getAttribute("aria-pressed")).toBe("true");
  });
});
