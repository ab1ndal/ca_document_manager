// @vitest-environment jsdom
// The kind a project opens on (setup flow Task 8): its first enabled kind. A project with
// Submittals only opens on Submittals (also when RFIs were remembered), an old `?rfi=` link says
// RFIs are off, and a first visit waits for the project's kinds instead of guessing RFIs.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

const P1 = "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f";
const state = { detail: null, release: null };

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
vi.mock("../lib/telemetry", () => ({ initTelemetry: () => {}, setTelemetryContext: () => {} }));
vi.mock("../lib/api", async (orig) => {
  const real = await orig();
  const get = async (path) => {
    if (path === "/api/me") return { name: "Sam", isAdmin: false, isPrincipal: false };
    if (path === "/api/projects") return { projects: [PROJECT] };
    return new Promise(() => {});
  };
  const api = { get, post: async () => ({}), postNoContent: async () => {} };
  api.forProject = () => ({
    get: (path) =>
      path === "" ? new Promise((resolve) => (state.release = () => resolve(state.detail))) : new Promise(() => {}),
  });
  return { ...real, createApi: () => api };
});
vi.mock("../pages/MainPage", () => ({
  default: ({ kind, initialNotice }) => (
    <div data-testid="main-page" data-kind={kind} data-rfi-at-render={new URL(window.location.href).searchParams.get("rfi") ?? ""}>
      {initialNotice?.message || ""}
    </div>
  ),
}));

const { default: App } = await import("../MsalApp.jsx");
const { projectKey } = await import("../lib/viewCache.js");

const PROJECT = { id: P1, name: "Zeta Hospital", status: "active", permissions: ["view"] };
const SUBMITTALS_ONLY = { itemKinds: ["submittal"], kinds: { submittal: { detailCompleteAt: "2026-12-08T10:00:00Z" } } };

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  state.release = null;
});

const kindParam = () => new URL(window.location.href).searchParams.get("kind");

describe("the kind a project opens on", () => {
  it("a first visit waits for the project's kinds, then opens a Submittals-only project on Submittals", async () => {
    state.detail = SUBMITTALS_ONLY;
    window.history.replaceState({}, "", `/?project=${P1}`);
    render(<App />);
    await waitFor(() => expect(state.release).toBeTypeOf("function"));
    expect(screen.queryByTestId("main-page")).toBeNull(); // no RFI page guessed
    state.release();
    const page = await screen.findByTestId("main-page");
    expect(page.dataset.kind).toBe("submittal");
    await waitFor(() => expect(kindParam()).toBe("submittal"));
  });

  it("a remembered RFIs page moves to Submittals once the detail says RFIs are off", async () => {
    state.detail = SUBMITTALS_ONLY;
    window.localStorage.setItem(projectKey(P1, "itemKind"), "rfi");
    window.history.replaceState({}, "", `/?project=${P1}`);
    render(<App />);
    expect((await screen.findByTestId("main-page")).dataset.kind).toBe("rfi");
    state.release();
    await waitFor(() => expect(screen.getByTestId("main-page").dataset.kind).toBe("submittal"));
  });

  it("an old ?rfi= link to a project with RFIs off says so and drops the RFI number", async () => {
    state.detail = SUBMITTALS_ONLY;
    window.history.replaceState({}, "", `/?project=${P1}&rfi=05887`);
    render(<App />);
    await waitFor(() => expect(state.release).toBeTypeOf("function"));
    state.release();
    await waitFor(() => expect(screen.getByTestId("main-page").dataset.kind).toBe("submittal"));
    expect(screen.getByTestId("main-page").textContent).toBe(
      "RFIs aren't turned on for this project. An Admin can turn them on in Project setup."
    );
    await waitFor(() => expect(kindParam()).toBe("submittal"));
    expect(new URL(window.location.href).searchParams.get("rfi")).toBeNull();
    // the URL is cleaned in an effect, before the page renders: it never sees the RFI number
    expect(screen.getByTestId("main-page").dataset.rfiAtRender).toBe("");
  });

  it("a project with both kinds opens on RFIs", async () => {
    state.detail = { itemKinds: ["rfi", "submittal"] };
    window.history.replaceState({}, "", `/?project=${P1}`);
    render(<App />);
    await waitFor(() => expect(state.release).toBeTypeOf("function"));
    state.release();
    expect((await screen.findByTestId("main-page")).dataset.kind).toBe("rfi");
    expect(kindParam()).toBeNull();
  });
});
