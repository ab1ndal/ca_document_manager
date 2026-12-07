// @vitest-environment jsdom
// The live line next to the sync status: a quiet "Live" dot (never announced), nothing while it
// (re)connects for under a minute, words when live updates are down longer or stopped.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";
import LiveStatus from "../LiveStatus.jsx";

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const region = (c) => c.querySelector('[role="status"]');
const DOWN_TIP = "Teammates' changes show when you refresh. Your edits still save.";

describe("LiveStatus", () => {
  it("live: a dot and 'Live' with its tooltip, outside the live region", () => {
    const { container } = render(<LiveStatus status="live" />);
    expect(container.textContent).toContain("Live");
    const live = container.querySelector("[title]");
    expect(live.getAttribute("title")).toBe("Teammates' changes to NYA columns show here as they're saved");
    expect(region(container).textContent).toBe("");
    expect(region(container).contains(live)).toBe(false);
  });

  it.each(["idle", "connecting", "hidden", "off"])("%s: nothing shown", (status) => {
    const { container } = render(<LiveStatus status={status} />);
    expect(container.textContent).toBe("");
  });

  it("reconnecting: nothing for a minute, then the words in the live region", () => {
    const { container, rerender } = render(<LiveStatus status="live" />);
    rerender(<LiveStatus status="reconnecting" />);
    expect(container.textContent).toBe("");
    act(() => vi.advanceTimersByTime(30000));
    rerender(<LiveStatus status="connecting" />);
    rerender(<LiveStatus status="reconnecting" />);
    expect(container.textContent).toBe("");
    act(() => vi.advanceTimersByTime(30001));
    expect(region(container).textContent).toBe("Live updates are off for now. Reconnecting…");
    expect(region(container).getAttribute("title")).toBe(DOWN_TIP);
    rerender(<LiveStatus status="live" />);
    expect(region(container).textContent).toBe("");
    expect(container.textContent).toContain("Live");
  });

  it("off (kill switch) after being down: nothing", () => {
    const { container, rerender } = render(<LiveStatus status="reconnecting" />);
    act(() => vi.advanceTimersByTime(61000));
    rerender(<LiveStatus status="off" />);
    expect(container.textContent).toBe("");
  });

  it("stopped: reload words in the live region", () => {
    const { container } = render(<LiveStatus status="stopped" />);
    expect(region(container).textContent).toBe("Live updates stopped. Reload the page to resume.");
  });
});
