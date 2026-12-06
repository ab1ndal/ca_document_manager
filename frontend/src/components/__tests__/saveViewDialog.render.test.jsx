// @vitest-environment jsdom
// Save as view: "Copy this view's NYA columns (empty)" — on by default when the view owns NYA
// columns, the user may edit NYA values and the copy is shared; disabled with the reason for a
// private copy; what it sends.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import SaveViewDialog from "../SaveViewDialog.jsx";

afterEach(cleanup);

const INC3 = { id: "v3", name: "INC 3", visibility: "shared" };
const HOT = { id: "hot", key: "nya:hot", name: "Hot", type: "text", scope: "view", viewId: "v3", options: [] };
const ENGR = { id: "engr", key: "nya:engr", name: "Engr", type: "text", scope: "project", viewId: null, options: [] };

function open(over = {}) {
  const onSave = vi.fn(async () => null);
  render(
    <SaveViewDialog
      open
      onOpenChange={vi.fn()}
      view={INC3}
      views={[INC3]}
      canShared
      sharedReason=""
      onSave={onSave}
      internal={[HOT, ENGR]}
      canInternal
      {...over}
    />
  );
  return onSave;
}
const copyBox = () => screen.queryByRole("checkbox", { name: "Copy this view's NYA columns (empty)" });
const save = () => act(async () => {
  fireEvent.click(screen.getByRole("button", { name: "Save view" }));
});

describe("SaveViewDialog: NYA columns", () => {
  it("save as copy checkbox on by default for a shared copy, and sent", async () => {
    const onSave = open();
    fireEvent.click(screen.getByRole("radio", { name: /Everyone on the project/ }));
    expect(copyBox().checked).toBe(true);
    expect(copyBox().disabled).toBe(false);
    await save();
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ visibility: "shared", copyInternalColumns: true }));
  });

  it("disabled for a private copy, with the reason", async () => {
    const onSave = open();
    expect(copyBox().disabled).toBe(true);
    expect(copyBox().checked).toBe(false);
    expect(screen.getByText("Only shared views can have their own NYA columns")).toBeTruthy();
    await save();
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ visibility: "private", copyInternalColumns: false }));
  });

  it("unticked: not copied", async () => {
    const onSave = open();
    fireEvent.click(screen.getByRole("radio", { name: /Everyone on the project/ }));
    fireEvent.click(copyBox());
    await save();
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ copyInternalColumns: false }));
  });

  it("not shown when the view owns no NYA columns or the user can't edit NYA values", () => {
    open({ internal: [ENGR] });
    expect(copyBox()).toBeNull();
    cleanup();
    open({ canInternal: false });
    expect(copyBox()).toBeNull();
  });
});
