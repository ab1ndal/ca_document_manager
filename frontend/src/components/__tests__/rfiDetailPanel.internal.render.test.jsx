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

// ---------------------------------------------------------------- Person fields (people Task 9)
const ENGR = { id: "engr", key: "nya:engr", name: "Engr", type: "person", scope: "project" };
const ES = "e00000000001";
const AZ = "e00000000002";
const JB = "e00000000003";
const DIRECTORY = [
  { id: ES, kind: "staff", name: "Eleanor Siow", initials: "ES", status: "active" },
  { id: AZ, kind: "outside_person", name: "Ana Zhou", initials: "AZ", status: "active" },
  { id: JB, kind: "staff", name: "Jay Bell", initials: "JB", status: "inactive" },
];
const personAnswer = async () => ({
  fields: [{ key: "nya:engr", value: [ES], version: 2 }],
  internalPeople: { [ES]: { label: "Eleanor Siow (ES)", initials: "ES", status: "active" } },
});
const picker = (over = {}) => ({ people: DIRECTORY, canSeeInactive: false, canManage: false, loading: false, error: null, reload: vi.fn(), ...over });

describe("Person fields in the detail panel", () => {
  it("shows the label from the detail read's internalPeople (read-only users see the label only)", async () => {
    render(<InternalFields api={apiWith(personAnswer)} viewId="v1" rfiId="r1" columns={[ENGR]} edits={{}} canEdit={false} />);
    await flush();
    expect(screen.getByText("Eleanor Siow (ES)")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /team|Assign/ })).toBeNull();
    expect(document.body.innerHTML).not.toContain(ES);
  });

  it("an editor changes the team in a popover; Done saves the list with the fetched version", async () => {
    const onSave = vi.fn(async (_c, value) => ({ value, version: 3 }));
    render(<InternalFields api={apiWith(personAnswer)} viewId="v1" rfiId="r1" columns={[ENGR]} edits={{}} canEdit onSave={onSave} personPicker={picker()} />);
    await flush();
    expect(screen.getByText(/Team: Eleanor Siow/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Change team for Engr" }));
    await flush();
    fireEvent.click(screen.getByRole("option", { name: /Ana Zhou/ }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await flush();
    expect(onSave).toHaveBeenCalledTimes(1);
    expect(onSave.mock.calls[0].slice(1, 4)).toEqual([[ES, AZ], 2, [ES]]);
    expect(screen.queryByRole("button", { name: "Done" })).toBeNull();
  });

  it("Done without a change and Escape save nothing", async () => {
    const onSave = vi.fn();
    render(<InternalFields api={apiWith(personAnswer)} viewId="v1" rfiId="r1" columns={[ENGR]} edits={{}} canEdit onSave={onSave} personPicker={picker()} />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Change team for Engr" }));
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Change team for Engr" }));
    await flush();
    fireEvent.click(screen.getByRole("option", { name: /Ana Zhou/ }));
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "Escape" });
    await flush();
    expect(onSave).not.toHaveBeenCalled();
  });

  it("opening reserves the cell; a close without a save frees it; a save carries the reservation", async () => {
    const cellLock = { begin: vi.fn(() => "h1"), end: vi.fn(), saveOptions: vi.fn(() => ({ lease: "L", session: "S" })) };
    const onSave = vi.fn(async (_c, value) => ({ value, version: 3 }));
    render(<InternalFields api={apiWith(personAnswer)} viewId="v1" rfiId="r1" columns={[ENGR]} edits={{}} canEdit onSave={onSave} cellLock={cellLock} personPicker={picker()} />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Change team for Engr" }));
    await flush();
    expect(cellLock.begin).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await flush();
    expect(cellLock.end).toHaveBeenCalledWith("h1");
    fireEvent.click(screen.getByRole("button", { name: "Change team for Engr" }));
    await flush();
    fireEvent.click(screen.getByRole("option", { name: /Ana Zhou/ }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await flush();
    expect(onSave.mock.calls[0][4]).toEqual({ lease: "L", session: "S" });
  });

  it("an inactive person picked by a manager is saved with allowInactive", async () => {
    const onSave = vi.fn(async (_c, value) => ({ value, version: 3 }));
    render(<InternalFields api={apiWith(personAnswer)} viewId="v1" rfiId="r1" columns={[ENGR]} edits={{}} canEdit onSave={onSave} personPicker={picker({ canSeeInactive: true, canManage: true })} />);
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Change team for Engr" }));
    await flush();
    fireEvent.click(screen.getByRole("switch", { name: "Show inactive / former" }));
    fireEvent.click(screen.getByRole("option", { name: /Jay Bell/ }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await flush();
    expect(onSave.mock.calls[0][1]).toEqual([ES, JB]);
    expect(onSave.mock.calls[0][4]).toEqual({ allowInactive: true });
  });
});
