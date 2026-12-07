// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/lib/telemetry", () => ({ reportError: vi.fn() }));

import ErrorBoundary from "../ErrorBoundary.jsx";
import { reportError } from "@/lib/telemetry";

function Boom() {
  throw new Error("render failed");
}

describe("ErrorBoundary", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("reports render errors with kind render", () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    render(
      <ErrorBoundary>
        <Boom />
      </ErrorBoundary>,
    );
    expect(screen.getByRole("alert")).toBeTruthy();
    expect(reportError).toHaveBeenCalledTimes(1);
    const [err, opts] = reportError.mock.calls[0];
    expect(err.message).toBe("render failed");
    expect(opts).toEqual({ kind: "render" });
  });
});
