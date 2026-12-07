// @vitest-environment jsdom
// The People tab of the firm page (people-directory Task 8b): Admins only; a Principal opening
// `?tab=people` gets the Projects overview; `who` pre-fills the search ("Open in the NYA list").
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import AdminPage from "../AdminPage.jsx";

const firm = {
  people: [
    { id: "fp00000001", name: "Eleanor Siow", initials: "ES", upn: "es@nyase.com", email: "es@nyase.com", reviewState: "kept", firmStatus: "active", source: "entra", entraState: "enabled", linked: true, projects: [], version: 1 },
    { id: "fp00000002", name: "Ana Zhou", initials: "AZ", upn: "az@nyase.com", email: "az@nyase.com", reviewState: "kept", firmStatus: "active", source: "entra", entraState: "enabled", linked: true, projects: [], version: 1 },
  ],
  refresh: { running: false, lastStatus: null, lastCounts: {} }, source: "off", domains: [],
};

function makeApi() {
  const paths = [];
  return {
    paths,
    get: vi.fn((path) => {
      paths.push(path);
      if (path === "/api/firm/people") return Promise.resolve(firm);
      return new Promise(() => {});
    }),
    post: vi.fn(() => new Promise(() => {})),
    blob: vi.fn(() => new Promise(() => {})),
  };
}

beforeEach(() => {
  window.matchMedia = undefined;
});
afterEach(() => cleanup());

describe("People tab", () => {
  it("Admins see the People tab and the NYA list; `who` searches for the person", async () => {
    window.history.replaceState({}, "", "/?page=admin&tab=people&who=Ana%20Zhou");
    const api = makeApi();
    render(<AdminPage api={api} me={{ name: "Ada", isAdmin: true }} onBack={() => {}} onLogout={() => {}} />);
    expect(screen.getByRole("tab", { name: "People" }).getAttribute("aria-selected")).toBe("true");
    expect(await screen.findByText("NYA people")).toBeTruthy();
    expect(screen.getByRole("searchbox", { name: "Search the NYA list" }).value).toBe("Ana Zhou");
    expect(screen.getAllByRole("button", { name: /^Open / }).map((b) => b.textContent)).toEqual(["Ana Zhou"]);
    expect(api.paths).toContain("/api/firm/people");
    expect(window.location.search).not.toContain("who=");
  });

  it("a Principal opening ?tab=people by URL gets the Projects overview, never the NYA list", () => {
    window.history.replaceState({}, "", "/?page=admin&tab=people");
    const api = makeApi();
    render(<AdminPage api={api} me={{ name: "Pat", isPrincipal: true }} onBack={() => {}} onLogout={() => {}} />);
    expect(screen.queryByRole("tab", { name: "People" })).toBeNull();
    expect(screen.queryByText("NYA people")).toBeNull();
    expect(api.paths).not.toContain("/api/firm/people");
  });
});
