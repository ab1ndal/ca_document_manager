// @vitest-environment jsdom
// "Add increment views" on a project that already has views: the admin types the tag word and
// range (no defaults), may name each phase, and the request adds them (no second All RFIs).
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ViewsSection from "../ViewsSection.jsx";

afterEach(cleanup);

const listing = { mode: "conditions", views: [{ id: "all-1", name: "All RFIs", visibility: "shared", position: 0 }] };
const project = { sync: { lastIncrementalSuccessAt: "2026-12-01T00:00:00Z" } };

function show(props = {}) {
  const api = {
    get: vi.fn().mockResolvedValue({ value: [] }),
    post: vi.fn().mockResolvedValue({ views: [{}, {}], notices: [] }),
  };
  const onToast = vi.fn();
  const onChanged = vi.fn().mockResolvedValue(undefined);
  render(
    <ViewsSection api={api} project={project} listingState={{ state: "ready", listing }} canEditSettings canEditRules
      onChanged={onChanged} onEditViews={() => {}} onToast={onToast} {...props} />
  );
  return { api, onToast, onChanged };
}

describe("ViewsSection: Add increment views", () => {
  it("is offered under the views and adds named phases", async () => {
    const { api, onToast } = show();
    expect(screen.getByText("All RFIs")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add increment views" }));
    const word = await screen.findByLabelText("Tag word");
    expect(word.value).toBe("");
    expect(screen.queryByText(/Also create "All RFIs"/)).toBeNull(); // the project has one
    fireEvent.change(word, { target: { value: "PH" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Name of the view for PH 2"), { target: { value: "Structure" } });
    const submit = screen.getAllByRole("button", { name: "Add increment views" }).at(-1);
    fireEvent.click(submit);
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(api.post.mock.calls[0][1]).toEqual({
      preset: "increments", tagSet: { word: "PH", from: 1, to: 2 }, names: ["PH 1", "Structure"], withAll: false,
    });
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("Created 2 views.", "success"));
  });

  it("starts on a new tag word when views exist, and a saved set stays a choice", async () => {
    const zone = { id: "zone", name: "Zones", word: "Zone", values: { from: 1, to: 3 } };
    const { api } = show();
    api.get.mockResolvedValue({ value: [zone] });
    fireEvent.click(screen.getByRole("button", { name: "Add increment views" }));
    const select = await screen.findByLabelText("Tag set");
    expect(select.value).toBe(""); // "A new tag word" (not switched to the saved set)
    expect(screen.getByLabelText("Tag word")).toBeTruthy();
    fireEvent.change(select, { target: { value: "zone" } });
    expect(select.value).toBe("zone");
    fireEvent.change(select, { target: { value: "" } });
    expect(screen.getByLabelText("Tag word")).toBeTruthy();
  });

  it("a tag word saved meanwhile: retried on that set only with the typed phases, names kept", async () => {
    const { api } = show();
    const exists = Object.assign(new Error("exists"), { body: { error: "tag_set_exists" } });
    api.post.mockRejectedValueOnce(exists);
    fireEvent.click(screen.getByRole("button", { name: "Add increment views" }));
    fireEvent.change(await screen.findByLabelText("Tag word"), { target: { value: "PH" } });
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("Name of the view for PH 2"), { target: { value: "Structure" } });
    api.get.mockResolvedValue({ value: [{ id: "ph", name: "PH", word: "PH", values: { from: 1, to: 2 } }] });
    fireEvent.click(screen.getAllByRole("button", { name: "Add increment views" }).at(-1));
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(2));
    expect(api.post.mock.calls[1][1]).toEqual({ preset: "increments", tagSetId: "ph", names: ["PH 1", "Structure"], withAll: false });
  });

  it("is not offered without edit_settings", () => {
    show({ canEditSettings: false });
    expect(screen.queryByRole("button", { name: "Add increment views" })).toBeNull();
  });
});
