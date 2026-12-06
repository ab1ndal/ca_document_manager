// @vitest-environment jsdom
// The detail panel's "NYA fields": read on open, skeleton, failed read with Retry, edits with the
// fetched version (then the saved one), pending table edits win, conflict resolution.
import React from "react";
import { describe, it, expect, vi, afterEach } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import InternalFields from "../internal/InternalFields.jsx";

afterEach(cleanup);

const NOTES = { id: "notes", key: "nya:notes", name: "Addl Notes", type: "notes", scope: "project" };
const STATUS = { id: "st", key: "nya:st", name: "NYA status", type: "choice", options: [{ id: "o1", label: "In review" }] };
const flush = () => act(async () => {
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

function apiWith(get) {
  return { get: vi.fn(get) };
}
const answer = async () => ({
  fields: [
    { key: "nya:notes", value: "Full text of the note", version: 3, updatedBy: "Eleanor Siow", updatedAt: "2026-03-14T21:14:00Z" },
    { key: "nya:st", value: "o1", version: 1 },
  ],
});

describe("NYA fields in the detail panel", () => {
  it("reads on open and lists every NYA column of the view with labels", async () => {
    const api = apiWith(answer);
    render(<InternalFields api={api} viewId="v1" rfiId="r1" columns={[NOTES, STATUS]} edits={{}} canEdit={false} />);
    expect(screen.getByLabelText("Loading NYA fields")).toBeTruthy();
    await flush();
    expect(api.get.mock.calls[0][0]).toContain("/internal-values?rfiId=r1");
    expect(screen.getByText("Full text of the note")).toBeTruthy();
    expect(screen.getByText("In review")).toBeTruthy();
    expect(screen.queryByText("o1")).toBeNull();
    expect(screen.getByText(/Changed by Eleanor Siow/)).toBeTruthy();
  });

  it("a failed read says so with Retry, never an empty section", async () => {
    const get = vi.fn().mockRejectedValueOnce(new Error("x")).mockImplementation(answer);
    render(<InternalFields api={{ get }} viewId="v1" rfiId="r1" columns={[NOTES]} edits={{}} canEdit={false} />);
    await flush();
    expect(screen.getByText(/NYA fields couldn.t be loaded/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await flush();
    expect(screen.getByText("Full text of the note")).toBeTruthy();
  });

  it.each([
    ["409 not_in_view", Object.assign(new Error("c"), { status: 409, body: { error: "not_in_view" } })],
    ["404", Object.assign(new Error("n"), { status: 404 })],
  ])("a read refused with %s says where to open it, no Retry", async (_, err) => {
    const get = vi.fn().mockRejectedValue(err);
    render(<InternalFields api={{ get }} viewId="v1" rfiId="r1" columns={[NOTES]} edits={{}} canEdit={false} />);
    await flush();
    expect(screen.getByText("Open this RFI from a view to see its NYA fields.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  });

  it("an edit sends the fetched version, a second edit the saved one", async () => {
    const onSave = vi.fn(async (_c, value) => ({ value, version: onSave.mock.calls.length + 3 }));
    render(<InternalFields api={apiWith(answer)} viewId="v1" rfiId="r1" columns={[NOTES]} edits={{}} canEdit onSave={onSave} />);
    await flush();
    const box = screen.getByLabelText("Addl Notes");
    fireEvent.change(box, { target: { value: "New note" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(onSave.mock.calls[0].slice(1)).toEqual(["New note", 3, "Full text of the note"]);
    fireEvent.change(screen.getByLabelText("Addl Notes"), { target: { value: "Again" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await flush();
    expect(onSave.mock.calls[1].slice(1)).toEqual(["Again", 4, "New note"]);
  });

  it("a pending table edit wins over the fetched value; a conflict offers Keep theirs / Use mine", async () => {
    const onRetry = vi.fn();
    const onDiscard = vi.fn();
    const edits = { "r1|nya:notes": { rfiId: "r1", key: "nya:notes", value: "Mine", status: "conflict", theirs: { value: "Theirs", updatedBy: "Eleanor Siow" } } };
    render(<InternalFields api={apiWith(answer)} viewId="v1" rfiId="r1" columns={[NOTES]} edits={edits} canEdit onRetry={onRetry} onDiscard={onDiscard} />);
    await flush();
    expect(screen.getByLabelText("Addl Notes").value).toBe("Mine");
    expect(screen.getByText(/Eleanor Siow changed it/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use mine" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep theirs" }));
    expect(onRetry).toHaveBeenCalledWith(NOTES);
    expect(onDiscard).toHaveBeenCalledWith(NOTES);
  });

  it("opened from Find RFI outside the view: says where to open it, reads nothing", async () => {
    const api = apiWith(answer);
    render(<InternalFields api={api} viewId="v1" rfiId="r1" columns={[NOTES]} edits={{}} notInView />);
    await flush();
    expect(screen.getByText("Open this RFI from a view to see its NYA fields.")).toBeTruthy();
    expect(api.get).not.toHaveBeenCalled();
  });
});
