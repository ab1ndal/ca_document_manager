// @vitest-environment jsdom
// Every page header uses the account menu (initials; name + Sign out inside), not a bare
// name and a Sign out button.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import AdminPage from "../AdminPage.jsx";
import ProjectPickerPage from "../ProjectPickerPage.jsx";
import DashboardPage from "../DashboardPage.jsx";

afterEach(cleanup);

const me = { name: "Ana Ruiz", isAdmin: true };
const pendingApi = { get: vi.fn(() => new Promise(() => {})), post: vi.fn(() => new Promise(() => {})) };

async function expectAccountMenu(onLogout) {
  expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
  const trigger = screen.getByRole("button", { name: "Account: Ana Ruiz" });
  expect(trigger.textContent).toBe("AR");
  fireEvent.keyDown(trigger, { key: "Enter" });
  const menu = await screen.findByRole("menu");
  fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
  expect(onLogout).toHaveBeenCalledTimes(1);
}

describe("account menu on every page header", () => {
  it("project picker", async () => {
    const onLogout = vi.fn();
    render(<ProjectPickerPage projects={[]} me={me} onChoose={() => {}} onOpenAdmin={() => {}} onLogout={onLogout} />);
    await expectAccountMenu(onLogout);
  });

  it("admin page", async () => {
    window.history.replaceState({}, "", "/?page=admin");
    const onLogout = vi.fn();
    render(<AdminPage api={pendingApi} me={me} onBack={() => {}} onLogout={onLogout} />);
    await expectAccountMenu(onLogout);
  });

  it("dashboard", async () => {
    window.history.replaceState({}, "", "/?project=p1&page=dashboard");
    const onLogout = vi.fn();
    const project = { id: "p1", name: "UCSF", status: "active", permissions: ["view"] };
    render(<DashboardPage api={pendingApi} me={me} project={project} projects={[project]}
      onSelectProject={() => {}} onShowProjects={() => {}} onBack={() => {}} onLogout={onLogout} />);
    await expectAccountMenu(onLogout);
  });
});
