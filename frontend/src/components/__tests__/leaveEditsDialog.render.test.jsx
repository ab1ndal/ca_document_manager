// @vitest-environment jsdom
// The in-app "N changes not saved" prompt before a view / group switch: Retry, Discard, Stay.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import LeaveEditsDialog from "../internal/LeaveEditsDialog.jsx";

afterEach(cleanup);

describe("LeaveEditsDialog", () => {
  it("names the count and the target; each button calls its action", () => {
    const onRetry = vi.fn();
    const onDiscard = vi.fn();
    const onStay = vi.fn();
    render(<LeaveEditsDialog pending={{ count: 2, failed: true, target: "INC 4" }} onRetry={onRetry} onDiscard={onDiscard} onStay={onStay} />);
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.getByText("2 changes not saved")).toBeTruthy();
    expect(screen.getByText(/Switching to INC 4 discards them/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard and switch" }));
    fireEvent.click(screen.getByRole("button", { name: "Stay" }));
    expect([onRetry, onDiscard, onStay].map((f) => f.mock.calls.length)).toEqual([1, 1, 1]);
  });

  it("no Retry when only conflicts are open; closed when nothing is pending", () => {
    const { rerender } = render(<LeaveEditsDialog pending={{ count: 1, failed: false }} />);
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    rerender(<LeaveEditsDialog pending={null} />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
