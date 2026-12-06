// @vitest-environment jsdom
// The line under an NYA cell someone else is editing: words (names, never ids), a lock icon
// hidden from screen readers, a full sentence with the keyboard hint, and a mouse-only button.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import LockChip from "../LockChip.jsx";

afterEach(cleanup);

const lock = (extra = {}) => ({ itemId: "r1", columnId: "c1", key: "nya:c1", name: "Maria Lopez", you: false, otherTab: false, ...extra });

describe("LockChip", () => {
  it("names the holder in normal flow, with the full sentence for screen readers", () => {
    const { container } = render(<LockChip lock={lock()} />);
    const line = container.firstChild;
    expect(line.className).not.toMatch(/\babsolute\b/);
    expect(line.textContent).toContain("Maria Lopez is editing");
    expect(line.getAttribute("title")).toBe("Maria Lopez is editing this cell. You can edit it when they finish.");
    expect(container.querySelector("svg").getAttribute("aria-hidden")).toBe("true");
    expect(container.querySelector(".sr-only").textContent).toBe(
      "Maria Lopez is editing this cell. You can edit it when they finish."
    );
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("no name -> A teammate", () => {
    const { container } = render(<LockChip lock={lock({ name: null })} />);
    expect(container.textContent).toContain("A teammate is editing");
  });

  it("with take over: the keyboard hint and a mouse-only button that doesn't open the row", () => {
    const onAction = vi.fn();
    const onRow = vi.fn();
    const { container } = render(
      <div onClick={onRow}>
        <LockChip lock={lock()} canTakeOver onAction={onAction} />
      </div>
    );
    expect(container.querySelector(".sr-only").textContent).toContain("Press Enter to take over");
    expect(container.querySelector("[title]").getAttribute("title")).toContain("Press Enter to take over");
    const button = screen.getByRole("button", { name: "Take over editing" });
    expect(button.getAttribute("tabindex")).toBe("-1");
    fireEvent.click(button);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onRow).not.toHaveBeenCalled();
  });

  it("my other tab: its own words and Edit here", () => {
    const onAction = vi.fn();
    const { container } = render(<LockChip lock={lock({ otherTab: true })} onAction={onAction} />);
    expect(container.textContent).toContain("Editing in your other tab");
    expect(container.querySelector(".sr-only").textContent).toContain("Press Enter to edit here");
    fireEvent.click(screen.getByRole("button", { name: "Edit here" }));
    expect(onAction).toHaveBeenCalledTimes(1);
  });

  it("a saved value on its way: 'X is saving', no action", () => {
    const { container } = render(<LockChip lock={lock({ saving: true })} canTakeOver onAction={vi.fn()} />);
    expect(container.textContent).toContain("Maria Lopez is saving");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("without take over: no button, no hint", () => {
    const { container } = render(<LockChip lock={lock()} onAction={vi.fn()} />);
    expect(screen.queryByRole("button")).toBeNull();
    expect(container.textContent).not.toContain("Press Enter");
  });

  it("outside the grid (detail panel): a focusable button and no Enter hint", () => {
    const { container } = render(<LockChip lock={lock()} canTakeOver onAction={vi.fn()} inGrid={false} id="x1" />);
    expect(container.firstChild.id).toBe("x1");
    expect(screen.getByRole("button", { name: "Take over editing" }).getAttribute("tabindex")).toBeNull();
    expect(container.textContent).not.toContain("Press Enter");
  });
});
