// @vitest-environment jsdom
// main.jsx boot: the dev sign-in renders without MSAL; without it the Entra path is unchanged.
import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";

const msal = vi.hoisted(() => ({
  pca: vi.fn(),
}));
vi.mock("@azure/msal-browser", () => ({
  EventType: { LOGIN_SUCCESS: "login", ACQUIRE_TOKEN_SUCCESS: "token" },
  InteractionStatus: { None: "none" },
  InteractionRequiredAuthError: class extends Error {},
  PublicClientApplication: function PCA(cfg) {
    msal.pca(cfg);
    this.addEventCallback = () => {};
    this.initialize = async () => {};
    this.getActiveAccount = () => null;
    this.getAllAccounts = () => [];
  },
}));
vi.mock("@azure/msal-react", () => ({
  MsalProvider: ({ children }) => <div data-testid="msal-provider">{children}</div>,
  useMsal: () => ({ instance: {}, inProgress: "none" }),
  useIsAuthenticated: () => false,
}));
vi.mock("../lib/telemetry", () => ({
  installGlobalHandlers: () => {},
  initTelemetry: () => {},
  setTelemetryContext: () => {},
}));
vi.mock("../App.jsx", () => ({ default: () => <div data-testid="entra-app" />, Workspace: () => <div data-testid="workspace" />, Spinner: () => null }));
vi.mock("../pages/LoginPage", () => ({ default: () => null }));

beforeEach(() => {
  vi.resetModules();
  msal.pca.mockClear();
  document.body.innerHTML = '<div id="root"></div>';
});
afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
});

describe("main.jsx boot", () => {
  it("dev mode: banner and workspace, MSAL never constructed, no Entra settings needed", async () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_AUTH_MODE", "dev");
    vi.stubEnv("VITE_API_BASE_URL", "http://localhost:8000");
    vi.stubEnv("VITE_ENTRA_CLIENT_ID", "");
    vi.stubEnv("VITE_ENTRA_TENANT_ID", "");
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 200 }));
    await import("../main.jsx");
    expect((await screen.findByRole("status")).textContent).toBe("Dev sign-in — local only");
    expect(await screen.findByTestId("workspace")).toBeTruthy();
    expect(msal.pca).not.toHaveBeenCalled();
  });

  it("without VITE_AUTH_MODE: MSAL is constructed and the Entra app renders", async () => {
    vi.stubEnv("DEV", true);
    vi.stubEnv("VITE_AUTH_MODE", "");
    vi.stubEnv("VITE_API_BASE_URL", "http://localhost:8000");
    vi.stubEnv("VITE_ENTRA_CLIENT_ID", "client");
    vi.stubEnv("VITE_ENTRA_TENANT_ID", "tenant");
    await import("../main.jsx");
    await waitFor(() => expect(screen.getByTestId("entra-app")).toBeTruthy());
    expect(msal.pca).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("status")).toBeNull();
  });
});
