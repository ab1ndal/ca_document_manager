// @vitest-environment jsdom
// Auto-fill suggestions on a cell a person wrote: "+N" adds them (a normal save), Dismiss
// stores them as dismissed (the view's handler), a failed dismiss is said.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import InternalCell from "../InternalCell.jsx";

afterEach(cleanup);

const column = { id: "c1", key: "nya:c1", name: "Reference detail", type: "text" };
const colDef = { field: "nya:c1", context: { internal: column }, editable: () => true };
const data = { id: "r1", "nya:c1": "typed", _suggest: { "nya:c1": ["1/S1", "2/S2"] } };
const cell = (context, node) =>
  render(<InternalCell value="typed" data={data} colDef={colDef} node={node} context={{ canEditInternal: true, ...context }} />);

describe("suggestions in a grid cell", () => {
  it("+N adds them; Dismiss hands them to the view", async () => {
    const setDataValue = vi.fn();
    const onDismissSuggestions = vi.fn(() => Promise.resolve());
    cell({ onDismissSuggestions }, { setDataValue });
    fireEvent.click(screen.getByRole("button", { name: "Add 2 found in ACC" }));
    expect(setDataValue).toHaveBeenCalledWith("nya:c1", "typed; 1/S1; 2/S2");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss 2 found in ACC" }));
    expect(onDismissSuggestions).toHaveBeenCalledWith(data, column, ["1/S1", "2/S2"]);
  });

  it("a refused dismiss is said", async () => {
    const onToast = vi.fn();
    cell({ onDismissSuggestions: () => Promise.reject(new Error("x")), onToast });
    fireEvent.click(screen.getByRole("button", { name: "Dismiss 2 found in ACC" }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith(expect.stringContaining("not dismissed"), "error"));
  });

  it("no Dismiss without a handler (read-only tables)", () => {
    cell({});
    expect(screen.queryByRole("button", { name: /Dismiss/ })).toBeNull();
  });
});
