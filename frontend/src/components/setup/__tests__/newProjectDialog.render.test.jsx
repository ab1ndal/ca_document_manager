// @vitest-environment jsdom
// New project: the source comes first (ACC picked; the others listed, inactive, "Coming
// later"), and the create request names it.
import React from "react";
import { describe, it, expect, afterEach, beforeEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import NewProjectDialog from "../NewProjectDialog.jsx";

beforeEach(() => {
  window.HTMLElement.prototype.scrollIntoView ??= () => {};
  window.HTMLElement.prototype.hasPointerCapture ??= () => false;
  window.HTMLElement.prototype.releasePointerCapture ??= () => {};
});
afterEach(cleanup);

function renderDialog(post = vi.fn().mockResolvedValue({ id: "main-hospital", name: "Main Hospital" })) {
  const api = { post };
  const onCreated = vi.fn().mockResolvedValue(undefined);
  const onOpenChange = vi.fn();
  render(<NewProjectDialog api={api} open onOpenChange={onOpenChange} onCreated={onCreated} />);
  return { api, onCreated, onOpenChange, dialog: screen.getByRole("dialog") };
}

function openSources(dialog) {
  const trigger = within(dialog).getByRole("combobox", { name: /Where do this project's RFIs and submittals come from/ });
  trigger.focus();
  fireEvent.keyDown(trigger, { key: "ArrowDown" });
  return trigger;
}

describe("NewProjectDialog source", () => {
  it("puts the source first, ACC picked, with its help and the next steps", () => {
    const { dialog } = renderDialog();
    const fields = [...dialog.querySelectorAll("form label")].map((l) => l.textContent);
    expect(fields[0]).toMatch(/Where do this project's RFIs and submittals come from/);
    expect(fields.slice(1)).toEqual(["Name", "Project ID"]);
    const trigger = within(dialog).getByRole("combobox");
    expect(trigger.textContent).toMatch(/Autodesk Construction Cloud \(ACC\)/);
    expect(dialog.textContent).toMatch(/Picks the setup steps\. It can't be changed later\./);
    expect(dialog.textContent).toMatch(/Next you'll connect ACC, choose the ACC project and add people/);
  });

  it("lists the other sources as inactive, coming later; they can't be picked", () => {
    const { dialog } = renderDialog();
    const trigger = openSources(dialog);
    const options = screen.getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual([
      "Autodesk Construction Cloud (ACC)",
      "Procore, Coming later",
      "Email / PDF, Coming later",
      "Excel log, Coming later",
    ]);
    expect(options.slice(1).every((o) => o.getAttribute("aria-disabled") === "true" || o.hasAttribute("data-disabled"))).toBe(true);
    // pointer and keyboard: a disabled item is never chosen
    fireEvent.click(options[1]);
    fireEvent.keyDown(options[1], { key: "Enter" });
    expect(trigger.textContent).toMatch(/Autodesk Construction Cloud/);
  });

  it("sends the source with the create request", async () => {
    const { api, onCreated, dialog } = renderDialog();
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Main Hospital" } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith(
      "/api/projects",
      { id: "main-hospital", name: "Main Hospital", source: "acc" },
      expect.objectContaining({ timeoutMs: expect.any(Number) })
    );
  });

  it("says a refused source in words", async () => {
    const err = Object.assign(new Error("400"), { status: 400, body: { error: "source_not_available" } });
    const { dialog } = renderDialog(vi.fn().mockRejectedValue(err));
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Main Hospital" } });
    fireEvent.click(screen.getByRole("button", { name: "Create project" }));
    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toMatch(/That source can't be set up yet/);
  });
});
