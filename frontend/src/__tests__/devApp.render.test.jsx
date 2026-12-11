// @vitest-environment jsdom
// Dev sign-in: no MSAL, a banner, and the API sees the constant dev token.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

const msal = vi.hoisted(() => ({ PublicClientApplication: vi.fn() }));
vi.mock("@azure/msal-browser", () => msal);
vi.mock("../lib/telemetry", () => ({ initTelemetry: () => {}, setTelemetryContext: () => {} }));
vi.mock("../pages/MainPage", () => ({ default: () => <div data-testid="main-page" /> }));

const { default: DevApp } = await import("../DevApp.jsx");

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("DevApp", () => {
  it("shows the banner, never builds MSAL, and calls the API with the dev token", async () => {
    const seen = [];
    vi.stubGlobal("fetch", async (url, init) => {
      seen.push(new Headers(init?.headers).get("Authorization"));
      return new Response(JSON.stringify({ projects: [], name: "Dev", isAdmin: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    render(<DevApp />);
    expect(screen.getByRole("status").textContent).toBe("Dev sign-in — local only");
    await waitFor(() => expect(seen.length).toBeGreaterThan(0));
    expect(seen.every((h) => h === "Bearer dev-local")).toBe(true);
    expect(msal.PublicClientApplication).not.toHaveBeenCalled();
  });
});
