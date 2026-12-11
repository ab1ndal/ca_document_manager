// @vitest-environment jsdom
// App routing to the firm admin page: `?page=admin` only for firm roles (others go back to the
// project page), it renders with no project selected, and the stale `?page=ops` link lands on
// the Server tab.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

const P1 = "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f";
const state = { me: null, projects: [] };

vi.mock("@azure/msal-react", () => {
  const account = { localAccountId: "u1", idTokenClaims: { oid: "u1" } };
  const instance = {
    getActiveAccount: () => account,
    getAllAccounts: () => [account],
    acquireTokenSilent: async () => ({ accessToken: "t" }),
  };
  return { useMsal: () => ({ instance, inProgress: "none" }), useIsAuthenticated: () => true };
});
vi.mock("../lib/authConfig", () => ({ apiScopes: ["api://x/.default"] }));
vi.mock("../lib/viewCache", () => ({ clearAllCaches: async () => {}, setCacheUser: async () => {} }));
vi.mock("../lib/telemetry", () => ({ initTelemetry: () => {}, setTelemetryContext: () => {} }));
vi.mock("../lib/api", async (orig) => {
  const real = await orig();
  const get = async (path) => {
    if (path === "/api/me") return state.me;
    if (path === "/api/projects") return { projects: state.projects };
    return new Promise(() => {});
  };
  const api = { get, post: async () => ({}), postNoContent: async () => {} };
  // the project detail (its kinds: none listed = RFIs); a first visit waits for it
  api.forProject = () => ({ get: async (path) => (path === "" ? {} : new Promise(() => {})) });
  return { ...real, createApi: () => api };
});
vi.mock("../pages/AdminPage", () => ({
  default: ({ initialTab, backLabel }) => (
    <div data-testid="admin-page">admin tab={String(initialTab)} back={backLabel}</div>
  ),
}));
vi.mock("../pages/MainPage", () => ({ default: ({ project }) => <div data-testid="main-page">{project.name}</div> }));
vi.mock("../pages/ProjectPickerPage", () => ({ default: () => <div data-testid="picker-page">picker</div> }));

const { default: App } = await import("../MsalApp.jsx");

const PROJECT = { id: P1, name: "Zeta Hospital", status: "active", permissions: ["view"] };

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("app routing to the admin page", () => {
  it("a non-firm user on ?page=admin is sent back to the project page", async () => {
    state.me = { name: "Sam", isAdmin: false, isPrincipal: false };
    state.projects = [PROJECT];
    window.history.replaceState({}, "", `/?project=${P1}&page=admin`);
    render(<App />);
    expect(await screen.findByTestId("main-page")).toBeTruthy();
    expect(screen.queryByTestId("admin-page")).toBeNull();
    await waitFor(() => expect(new URL(window.location.href).searchParams.get("page")).toBeNull());
  });

  it("?page=admin with no project selected renders the admin page", async () => {
    state.me = { name: "Ada", isAdmin: true, isPrincipal: false };
    state.projects = [];
    window.history.replaceState({}, "", "/?page=admin");
    render(<App />);
    const page = await screen.findByTestId("admin-page");
    expect(page.textContent).toContain("back=Choose a project");
    expect(page.textContent).toContain("tab=null");
    expect(new URL(window.location.href).searchParams.get("page")).toBe("admin");
  });

  it("?page=ops lands on the admin page's Server tab", async () => {
    state.me = { name: "Ada", isAdmin: true, isPrincipal: false };
    state.projects = [PROJECT];
    window.history.replaceState({}, "", "/?page=ops");
    render(<App />);
    const page = await screen.findByTestId("admin-page");
    expect(page.textContent).toContain("tab=server");
    await waitFor(() => expect(new URL(window.location.href).searchParams.get("page")).toBe("admin"));
  });
});
