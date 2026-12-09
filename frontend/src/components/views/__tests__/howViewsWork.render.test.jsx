// @vitest-environment jsdom
// "How views work": opens the short help, shows the full guide, closes with Esc, focus returns.
import React from "react";
import { describe, it, expect, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import HowViewsWork from "../HowViewsWork.jsx";

afterEach(cleanup);

describe("HowViewsWork", () => {
  it("opens, shows the guide, closes with Esc and gives focus back to the link", async () => {
    render(<HowViewsWork />);
    const link = screen.getByRole("button", { name: "How views work" });
    link.focus();
    fireEvent.click(link);
    const dialog = await screen.findByRole("dialog", { name: "How views work" });
    expect(dialog.textContent).toMatch(/Needs review/);
    expect(dialog.textContent).toMatch(/Table columns/);

    fireEvent.click(screen.getByRole("button", { name: "Read the full guide" }));
    expect(await screen.findByRole("dialog", { name: "The full guide" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "The three groups" })).toBeTruthy();
    expect(screen.getAllByRole("table").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "Back to the summary" }));
    expect(await screen.findByRole("dialog", { name: "How views work" })).toBeTruthy();

    fireEvent.keyDown(document.activeElement, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(link));
  });
});
