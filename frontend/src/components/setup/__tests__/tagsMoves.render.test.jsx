// @vitest-environment jsdom
// Setup -> Tags: a save that would move RFIs answers 409 moves_pending; the dialog lists the
// moves by view (numbers and words), Confirm resends with confirm: true, the toast names counts.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import TagsSection from "../TagsSection.jsx";
import { ApiError } from "@/lib/api";

afterEach(cleanup);

const SET = { id: "inc", name: "INC", word: "INC", values: { from: 1, to: 6 }, misspellings: [] };
const PENDING = {
  error: "moves_pending", rfis: 2, views: 1,
  moves: [{ view: "INC 3", count: 2, rfis: [{ number: "05221", from: "included", to: "review" }, { number: "05461", from: "not listed", to: "included" }], more: 0 }],
};

function setup() {
  const api = {
    get: vi.fn(async () => ({ version: 7, value: { tagSets: [SET] } })),
    put: vi.fn(async (_p, body) => {
      if (!body.confirm) throw new ApiError(409, PENDING);
      return { version: 8, value: body.value, moved: { rfis: 2, views: 1 } };
    }),
    post: vi.fn(async () => ({ findings: [] })),
  };
  const onToast = vi.fn();
  render(<TagsSection api={api} canEdit context={{ state: "ready", mode: "conditions", schema: null }} onToast={onToast} />);
  return { api, onToast };
}

describe("TagsSection save preview", () => {
  it("lists the moves, then confirm resends with confirm: true and toasts the counts", async () => {
    const { api, onToast } = setup();
    await act(() => Promise.resolve());
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "7" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "2 RFIs would move in 1 view" });
    expect(within(dialog).getByText("RFI 05221: Listed → Needs review")).toBeTruthy();
    expect(within(dialog).getByText("RFI 05461: Not listed → Listed")).toBeTruthy();
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(api.put.mock.calls[0][1].confirm).toBeUndefined();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Save and move them" }));
    });
    expect(api.put).toHaveBeenCalledTimes(2);
    expect(api.put.mock.calls[1][1]).toMatchObject({ version: 7, confirm: true });
    expect(onToast).toHaveBeenCalledWith("Saved. 2 RFIs moved in 1 view.", "success");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Cancel closes the dialog and saves nothing", async () => {
    const { api, onToast } = setup();
    await act(() => Promise.resolve());
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "7" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save" }));
    });
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(onToast).not.toHaveBeenCalled();
  });
});
