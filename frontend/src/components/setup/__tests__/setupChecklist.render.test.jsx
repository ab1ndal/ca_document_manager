// @vitest-environment jsdom
// The "Set up this project" checklist: ticks from the page's data, links open steps to their
// section, and "Make project active" (the same PATCH the status save uses) only after steps 1-5.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import SetupChecklist from "../SetupChecklist.jsx";
import ProjectDetails from "../ProjectDetails.jsx";
import ProjectStatusSection from "../ProjectStatusSection.jsx";

afterEach(cleanup);

const project = (over = {}) => ({
  id: "p1",
  name: "Main Hospital",
  status: "setup",
  permissions: ["view", "manage_members", "manage_project", "connect"],
  connection: { connected: true, accountName: "Jo Doe", accountEmail: "jo@example.com" },
  platformProject: { name: "Main Hospital ACC" },
  sync: { lastIncrementalSuccessAt: "2026-12-03T18:00:00+00:00", lastFullSuccessAt: null },
  ...over,
});
const pm = { email: "pm@example.com", role: "pm" };

function renderChecklist(props = {}) {
  const api = { patch: vi.fn().mockResolvedValue({ status: "active" }) };
  const onActivated = vi.fn().mockResolvedValue(undefined);
  const onToast = vi.fn();
  render(
    <SetupChecklist
      api={api}
      project={project()}
      detailReady
      members={[pm]}
      missingNames={2}
      views={[{ name: "All RFIs" }]}
      onActivated={onActivated}
      onToast={onToast}
      {...props}
    />
  );
  return { api, onActivated, onToast };
}

describe("SetupChecklist", () => {
  it("lists the six steps in order, the last one optional", () => {
    renderChecklist();
    const region = screen.getByRole("region", { name: "Set up this project" });
    const items = within(region).getAllByRole("listitem");
    const titles = ["Connect ACC", "Choose the ACC project", "Add a PM", "First sync done", "Create the views", "Name the fields"];
    expect(items).toHaveLength(6);
    items.forEach((li, i) => expect(li.textContent).toContain(titles[i]));
    expect(items[5].textContent).toMatch(/Optional/);
    expect(region.textContent).toMatch(/5 of 5 done/);
  });

  it("links an open step to its section", () => {
    renderChecklist({ project: project({ platformProject: null }) });
    const link = screen.getByRole("link", { name: /choose the acc project/i });
    expect(link.getAttribute("href")).toBe("#acc-project");
    const fields = screen.getByRole("link", { name: /name the fields/i });
    expect(fields.getAttribute("href")).toBe("#fields");
    // done steps have no link
    expect(screen.queryByRole("link", { name: /connect acc/i })).toBeNull();
  });

  it("keeps Make project active disabled until steps 1-5 are done", () => {
    renderChecklist({ members: [{ email: "s@example.com", role: "staff" }] });
    const button = screen.getByRole("button", { name: "Make project active" });
    expect(button.disabled).toBe(true);
    expect(document.getElementById(button.getAttribute("aria-describedby")).textContent).toMatch(/Finish steps 1.5 first/);
  });

  it("keeps it disabled while the data is still loading", () => {
    renderChecklist({ detailReady: false, members: null, missingNames: undefined });
    expect(screen.getByRole("button", { name: "Make project active" }).disabled).toBe(true);
  });

  it("activates with the status PATCH when steps 1-5 are done (unnamed fields don't block)", async () => {
    const { api, onActivated, onToast } = renderChecklist();
    const button = screen.getByRole("button", { name: "Make project active" });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    await waitFor(() => expect(onActivated).toHaveBeenCalled());
    expect(api.patch).toHaveBeenCalledWith("", { status: "active" }, expect.objectContaining({ timeoutMs: expect.any(Number) }));
    expect(onToast).toHaveBeenCalledWith(expect.stringMatching(/active/i), "success");
  });

  it("shows a failed activation where it happened", async () => {
    const api = { patch: vi.fn().mockRejectedValue(new Error("boom")) };
    render(<SetupChecklist api={api} project={project()} detailReady members={[pm]} missingNames={0} views={[{ name: "All RFIs" }]} onActivated={vi.fn()} onToast={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Make project active" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});

describe("Status at the bottom", () => {
  it("Details keeps the name only", () => {
    render(<ProjectDetails api={{}} project={project()} canEdit onSaved={vi.fn()} onToast={vi.fn()} />);
    expect(screen.getByLabelText("Name")).toBeTruthy();
    expect(screen.queryByText("Status")).toBeNull();
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  // Radix Select in jsdom: open with the keyboard, pick with Enter.
  function pickStatus(region, label) {
    window.HTMLElement.prototype.scrollIntoView ??= () => {};
    window.HTMLElement.prototype.hasPointerCapture ??= () => false;
    window.HTMLElement.prototype.releasePointerCapture ??= () => {};
    const trigger = within(region).getByRole("combobox");
    trigger.focus();
    fireEvent.keyDown(trigger, { key: "ArrowDown" });
    const option = screen.getByRole("option", { name: label });
    option.focus();
    fireEvent.keyDown(option, { key: "Enter" });
  }

  it("Project status holds the status select and saves with the same PATCH", async () => {
    const api = { patch: vi.fn().mockResolvedValue({}) };
    const onSaved = vi.fn().mockResolvedValue(undefined);
    const onToast = vi.fn();
    render(<ProjectStatusSection api={api} project={project()} canEdit onSaved={onSaved} onToast={onToast} />);
    const region = screen.getByRole("region", { name: "Project status" });
    expect(within(region).getByRole("button", { name: "Save status" }).disabled).toBe(true);

    pickStatus(region, "Active");
    const save = within(region).getByRole("button", { name: "Save status" });
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(api.patch).toHaveBeenCalledWith("", { status: "active" }, expect.objectContaining({ timeoutMs: expect.any(Number) }));
    expect(onToast).toHaveBeenCalledWith("Project status set to Active.", "success");
  });

  it("archiving asks first and only PATCHes once confirmed", async () => {
    const api = { patch: vi.fn().mockResolvedValue({}) };
    const onSaved = vi.fn().mockResolvedValue(undefined);
    render(<ProjectStatusSection api={api} project={project({ status: "active" })} canEdit onSaved={onSaved} onToast={vi.fn()} />);
    const region = screen.getByRole("region", { name: "Project status" });

    pickStatus(region, "Archived");
    fireEvent.click(within(region).getByRole("button", { name: "Archive project" }));
    const dialog = await screen.findByRole("alertdialog").catch(() => screen.findByRole("dialog"));
    expect(dialog.textContent).toMatch(/Archive this project\?/);
    expect(api.patch).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole("button", { name: "Archive project" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(api.patch).toHaveBeenCalledWith("", { status: "archived" }, expect.objectContaining({ timeoutMs: expect.any(Number) }));
  });

  it("readers see the status without a control", () => {
    render(<ProjectStatusSection api={{}} project={project({ status: "active" })} canEdit={false} onSaved={vi.fn()} onToast={vi.fn()} />);
    const region = screen.getByRole("region", { name: "Project status" });
    expect(region.textContent).toMatch(/Active/);
    expect(within(region).queryByRole("combobox")).toBeNull();
  });
});
