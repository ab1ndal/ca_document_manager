// @vitest-environment jsdom
// The header's avatar menu: initials on the button, the user's name and Sign out inside.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import UserMenu from "../UserMenu.jsx";

afterEach(cleanup);

const open = () => {
  fireEvent.keyDown(screen.getByRole("button", { name: "Account: Ana Ruiz" }), { key: "Enter" });
  return screen.findByRole("menu");
};

describe("UserMenu", () => {
  it("shows the initials; the menu names the user and signs out", async () => {
    const onLogout = vi.fn();
    render(<UserMenu name="Ana Ruiz" onLogout={onLogout} />);
    expect(screen.getByRole("button", { name: "Account: Ana Ruiz" }).textContent).toBe("AR");
    const menu = await open();
    expect(within(menu).getByText("Ana Ruiz")).toBeTruthy();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);
  });

  it("without a name: a neutral label, Sign out still there", async () => {
    render(<UserMenu name="" onLogout={() => {}} />);
    fireEvent.keyDown(screen.getByRole("button", { name: "Account" }), { key: "Enter" });
    const menu = await screen.findByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Sign out" })).toBeTruthy();
  });
});
