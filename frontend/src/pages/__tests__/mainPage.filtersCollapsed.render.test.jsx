// @vitest-environment jsdom
// MainPage → the collapsed filter bar is labelled "Filters", shows the active search as a count
// and unsaved view edits as a dot; the chevron's label says the same for screen readers.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { NotFoundError } from "@/lib/api";

vi.mock("@/components/ColumnsPanel", () => ({ default: () => null }));
vi.mock("@/components/RFITable", () => ({ default: () => <div data-testid="rfi-table" /> }));
// unsaved view edits come from the sheet; here the summary says so directly
const dirty = { value: false };
vi.mock("@/lib/views", async (orig) => {
  const mod = await orig();
  return { ...mod, viewSummary: (...args) => ({ ...mod.viewSummary(...args), dirty: dirty.value }) };
});

import MainPage from "../MainPage.jsx";

const PERMS = ["view", "export", "decide", "edit_rules", "manage_members", "edit_settings"];
const project = { id: "p-cols", name: "Main Hospital", status: "active", permissions: PERMS };
const col = (key, label) => ({ key, label, enabled: true, order: 1, type: "string" });
const VIEW = (id, name, position) => ({
  id, name, visibility: "shared", position, version: 1, canEdit: true, canEditBase: false,
  query: "", columns: [col("title", "Title")], filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
});

const ONE_VIEW = { mode: "conditions", canCreateShared: true, views: [VIEW("v1", "INC 1", 0)] };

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

const strip = () => screen.queryByTestId("filters-strip");

async function collapse() {
  fireEvent.click(await screen.findByRole("button", { name: "Hide filters" }));
  return screen.getByRole("button", { name: /^Show filters/ });
}

describe("MainPage collapsed filter bar", () => {
  beforeEach(() => {
    dirty.value = false;
  });

  it("collapsed bar shows the Filters label", async () => {
    renderPage(stubApi({ listing: ONE_VIEW }));
    expect(strip()).toBeNull();
    const toggle = await collapse();
    expect(strip().textContent).toContain("Filters");
    expect(toggle.getAttribute("aria-label")).toBe("Show filters");
    // the strip is a mouse target only: a presentational box, not a hidden interactive control
    expect(strip().tagName).toBe("DIV");
    expect(strip().getAttribute("role")).toBe("presentation");
    expect(strip().hasAttribute("aria-hidden")).toBe(false);
    expect(strip().hasAttribute("tabindex")).toBe(false);
  });

  it("clicking the strip opens the filters", async () => {
    renderPage(stubApi({ listing: ONE_VIEW }));
    await collapse();
    fireEvent.click(strip());
    expect(await screen.findByRole("button", { name: "Hide filters" })).toBeTruthy();
    expect(strip()).toBeNull();
  });

  it("typed but not searched text is not an active filter", async () => {
    renderPage(stubApi({ listing: ONE_VIEW }));
    fireEvent.change(await screen.findByLabelText("Search"), { target: { value: "pile" } });
    const toggle = await collapse();
    expect(screen.queryByTestId("filters-active")).toBeNull();
    expect(toggle.getAttribute("aria-label")).toBe("Show filters");
  });

  it("searched text shows 1 active on the strip and in the toggle's label", async () => {
    renderPage(stubApi({ listing: ONE_VIEW }));
    fireEvent.change(await screen.findByLabelText("Search"), { target: { value: "pile" } });
    fireEvent.click(screen.getByRole("button", { name: "Search RFIs" }));
    const toggle = await collapse();
    expect(screen.getByTestId("filters-active").textContent).toBe("1");
    expect(toggle.getAttribute("aria-label")).toBe("Show filters (1 active)");
    expect(toggle.getAttribute("title")).toBe("Show filters (1 active)");
  });

  it("no badge with no active filter", async () => {
    renderPage(stubApi({ listing: ONE_VIEW }));
    fireEvent.change(await screen.findByLabelText("Search"), { target: { value: "   " } });
    await collapse();
    expect(screen.queryByTestId("filters-active")).toBeNull();
    expect(screen.queryByTestId("filters-unsaved")).toBeNull();
  });

  it("unsaved view edits show the dot, not a count, and the toggle says unsaved view changes", async () => {
    dirty.value = true;
    window.history.replaceState({}, "", "/?view=v5");
    const listing = { mode: "conditions", canCreateShared: true, views: [VIEW("v5", "INC 5", 0)] };
    const api = stubApi({ listing });
    renderPage(api);
    await waitFor(() => expect(api.get).toHaveBeenCalledWith("/views?kind=rfi", expect.anything()));
    await act(() => Promise.resolve());
    const toggle = await collapse();
    expect(screen.getByTestId("filters-unsaved")).toBeTruthy();
    expect(screen.queryByTestId("filters-active")).toBeNull();
    expect(toggle.getAttribute("aria-label")).toBe("Show filters (unsaved view changes)");
    fireEvent.click(toggle);
    fireEvent.change(await screen.findByLabelText("Search"), { target: { value: "pile" } });
    fireEvent.click(screen.getByRole("button", { name: "Search RFIs" }));
    expect((await collapse()).getAttribute("aria-label")).toBe("Show filters (1 active, unsaved view changes)");
  });
});
