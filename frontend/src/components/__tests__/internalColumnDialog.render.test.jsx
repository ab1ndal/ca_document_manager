// @vitest-environment jsdom
// New NYA column / Edit NYA column: what it sends, which scopes are allowed and why, the words
// that say type and scope are permanent, refusals kept inline with the typed values.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import InternalColumnDialog from "../columns/InternalColumnDialog.jsx";
import { nyaRights } from "@/lib/internalColumnsPanel";

afterEach(cleanup);

const SHARED = { id: "v3", name: "INC 3", visibility: "shared", canEdit: true, version: 4 };
const SOURCE = { catalog: { fields: [{ key: "title", name: "Title" }] }, internal: [] };

function open(over = {}) {
  const onSubmit = vi.fn(async () => null);
  const onOpenChange = vi.fn();
  const props = {
    open: true, onOpenChange, mode: "create", view: SHARED, rights: nyaRights({ view: SHARED, canSettings: true }),
    fieldSource: SOURCE, onSubmit, onReload: vi.fn(async () => {}), ...over,
  };
  render(<InternalColumnDialog {...props} />);
  return props;
}
const typeName = (text) => fireEvent.change(screen.getByLabelText("Name"), { target: { value: text } });
const submit = async () => {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Add column" }));
  });
};

describe("InternalColumnDialog (create)", () => {
  it("posts name, type and scope; this view is the default scope", async () => {
    const p = open();
    typeName("  Hot  ");
    await submit();
    expect(p.onSubmit).toHaveBeenCalledWith({ name: "Hot", type: "text", scope: "view" });
  });

  it("offers seven types, Person included", () => {
    open();
    for (const t of ["Text", "Notes", "Date", "Choice", "Yes/No", "Number", "Person"]) {
      expect(screen.getByRole("radio", { name: new RegExp(`^${t.replace("/", "\\/")}`) })).toBeTruthy();
    }
    expect(screen.getByText("Need to assign people? Use the Person type; a Text column's values can be converted to it.")).toBeTruthy();
  });

  it("Person type forces project scope, with the reason shown", async () => {
    const p = open();
    typeName("Engr");
    fireEvent.click(screen.getByRole("radio", { name: /^Person/ }));
    const thisView = screen.getByRole("radio", { name: /This view/ });
    expect(thisView.disabled).toBe(true);
    expect(screen.getByText("A Person column belongs to the whole project, so every view shows the same team.")).toBeTruthy();
    expect(screen.getByRole("radio", { name: /Whole project/ }).checked).toBe(true);
    await submit();
    expect(p.onSubmit).toHaveBeenCalledWith({ name: "Engr", type: "person", scope: "project" });
  });

  it("Person type needs edit_settings: without it nothing can be added", async () => {
    const p = open({ rights: nyaRights({ view: SHARED, canSettings: false }) });
    typeName("Engr");
    fireEvent.click(screen.getByRole("radio", { name: /^Person/ }));
    expect(screen.getByRole("radio", { name: /Whole project/ }).disabled).toBe(true);
    await submit();
    expect(p.onSubmit).not.toHaveBeenCalled();
  });

  it("scope help texts and the permanence line", () => {
    open();
    expect(screen.getByText("Values belong to INC 3 only; other views keep their own.")).toBeTruthy();
    expect(screen.getByText("One value per RFI, shared by every view that shows it (e.g. Engr).")).toBeTruthy();
    expect(screen.getByText("Scope can't be changed later; the type can't either, except Text to Notes.")).toBeTruthy();
  });

  it("scope radios are disabled per permission and view visibility, with the reason", () => {
    const mine = { ...SHARED, visibility: "private" };
    open({ view: mine, rights: nyaRights({ view: mine, canSettings: true }) });
    const thisView = screen.getByRole("radio", { name: /This view/ });
    expect(thisView.disabled).toBe(true);
    expect(screen.getByText("Only shared views can have their own NYA columns")).toBeTruthy();
    expect(screen.getByRole("radio", { name: /Whole project/ }).checked).toBe(true);
    cleanup();
    open({ rights: nyaRights({ view: SHARED, canSettings: false }) });
    expect(screen.getByRole("radio", { name: /Whole project/ }).disabled).toBe(true);
    expect(screen.getByText("Needs project settings rights")).toBeTruthy();
  });

  it("choice: options with the blank choice first, sent without ids", async () => {
    const p = open();
    typeName("NYA status");
    fireEvent.click(screen.getByRole("radio", { name: /^Choice/ }));
    expect(screen.getByText("— None —")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add option" }));
    fireEvent.change(screen.getByLabelText("Option 1 name"), { target: { value: "In review" } });
    fireEvent.click(screen.getByRole("button", { name: "Add option" }));
    fireEvent.change(screen.getByLabelText("Option 2 name"), { target: { value: "Uploaded" } });
    await submit();
    expect(p.onSubmit).toHaveBeenCalledWith({
      name: "NYA status", type: "choice", scope: "view",
      options: [{ label: "In review", retired: false }, { label: "Uploaded", retired: false }],
    });
  });

  it("a name like an ACC field is a warning, not an error", async () => {
    const p = open();
    typeName("title");
    expect(screen.getByText("An ACC field is also named Title. Both can be shown; this one is marked NYA.")).toBeTruthy();
    await submit();
    expect(p.onSubmit).toHaveBeenCalled();
  });

  it("duplicate name: shown inline, the dialog stays open", async () => {
    const p = open({ onSubmit: vi.fn(async () => ({ text: "INC 3 already has a column named Notes.", stale: false })) });
    typeName("Notes");
    await submit();
    expect(screen.getByRole("alert").textContent).toContain("INC 3 already has a column named Notes.");
    expect(p.onOpenChange).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Reload view" })).toBeNull();
  });

  it("stale view: offers Reload and keeps the typed values", async () => {
    const p = open({ onSubmit: vi.fn(async () => ({ text: "This view changed since you opened the panel. Reload it to add the column.", stale: true })) });
    typeName("Hot");
    await submit();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reload view" }));
    });
    expect(p.onReload).toHaveBeenCalled();
    expect(screen.getByLabelText("Name").value).toBe("Hot");
  });

  it("an empty name is refused before sending", async () => {
    const p = open();
    await submit();
    expect(p.onSubmit).not.toHaveBeenCalled();
    expect(screen.getByText("Give the column a name.")).toBeTruthy();
  });
});

describe("InternalColumnDialog (edit)", () => {
  const status = {
    id: "status", key: "nya:status", name: "NYA status", type: "choice", scope: "view", viewId: "v3", version: 3,
    options: [{ id: "o1", label: "Drafting", retired: false }, { id: "o2", label: "Old step", retired: true }],
  };

  it("shows labels, never option or column ids; type and scope are fixed", () => {
    open({ mode: "edit", column: status });
    const text = document.body.textContent;
    expect(text).not.toMatch(/\bo1\b|\bo2\b|nya:status/);
    expect(screen.getByDisplayValue("Drafting")).toBeTruthy();
    expect(screen.getByText("Retired")).toBeTruthy();
    expect(screen.queryByRole("radio")).toBeNull();
    expect(screen.getByText("Scope can't be changed later; the type can't either, except Text to Notes.")).toBeTruthy();
  });

  it("sends only what changed: retire and rename keep the option ids", async () => {
    const p = open({ mode: "edit", column: status });
    fireEvent.click(screen.getByRole("button", { name: "Retire Drafting" }));
    fireEvent.change(screen.getByDisplayValue("Old step"), { target: { value: "Older step" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    });
    expect(p.onSubmit).toHaveBeenCalledWith({
      options: [{ id: "o1", label: "Drafting", retired: true }, { id: "o2", label: "Older step", retired: true }],
    });
  });

  it("a Text column offers Change to Notes, sent as type notes; other types don't", async () => {
    const draft = { id: "draft", key: "nya:draft", name: "NYA Draft Response", type: "text", scope: "project", version: 2, options: [] };
    const p = open({ mode: "edit", column: draft });
    const box = screen.getByRole("checkbox", { name: /Change to Notes/ });
    expect(document.body.textContent).toContain("The table shows the first 200 characters; the detail panel and export show all of it.");
    fireEvent.click(box);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    });
    expect(p.onSubmit).toHaveBeenCalledWith({ type: "notes" });
    cleanup();
    open({ mode: "edit", column: status });
    expect(screen.queryByRole("checkbox", { name: /Change to Notes/ })).toBeNull();
  });

  it("saved options can't be removed, only retired; Archive column is offered", () => {
    const onArchive = vi.fn();
    open({ mode: "edit", column: status, onArchive });
    expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Archive column" }));
    expect(onArchive).toHaveBeenCalled();
  });
});

describe("InternalColumnDialog: Fill automatically", () => {
  const save = async () => {
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    });
  };

  it("turns the detail references rule on for a project Text column", async () => {
    const ref = { id: "rd", key: "nya:rd", name: "Reference detail", type: "text", scope: "project", version: 1, options: [] };
    const p = open({ mode: "edit", column: ref });
    expect(document.body.textContent).toContain("Cells people edited are never changed");
    fireEvent.click(screen.getByRole("checkbox", { name: /Detail references from the title/ }));
    await save();
    expect(p.onSubmit).toHaveBeenCalledWith({ autofill: { rule: "detail_refs" } });
  });

  it("a Files column takes the name filter; turning it off sends null", async () => {
    const ssk = { id: "ssk", key: "nya:ssk", name: "SSK#", type: "files", scope: "project", version: 3, options: [], autofill: { rule: "attachments", v: 1, contains: "SSK" } };
    const p = open({ mode: "edit", column: ssk });
    fireEvent.change(screen.getByLabelText("Name contains"), { target: { value: "SK-" } });
    await save();
    expect(p.onSubmit).toHaveBeenCalledWith({ autofill: { rule: "attachments", contains: "SK-" } });
    cleanup();
    const q = open({ mode: "edit", column: ssk });
    fireEvent.click(screen.getByRole("checkbox", { name: /ACC attachments whose name contains/ }));
    await save();
    expect(q.onSubmit).toHaveBeenCalledWith({ autofill: null });
  });

  it("Change to Notes is off while a rule is set, and says why", async () => {
    const ref = { id: "rd", key: "nya:rd", name: "Reference detail", type: "text", scope: "project", version: 1, options: [], autofill: { rule: "detail_refs", v: 1 } };
    const p = open({ mode: "edit", column: ref });
    const box = screen.getByRole("checkbox", { name: /Change to Notes/ });
    expect(box.disabled).toBe(true);
    expect(document.body.textContent).toContain("Turn off Fill automatically first: a Notes column can't be filled automatically.");
    fireEvent.click(screen.getByRole("checkbox", { name: /Detail references from the title/ })); // rule off
    expect(box.disabled).toBe(false);
    fireEvent.click(box);
    await save();
    expect(p.onSubmit).toHaveBeenCalledWith({ type: "notes", autofill: null });
  });

  it("a view-scope column offers no rule", () => {
    open({ mode: "edit", column: { id: "h", key: "nya:h", name: "Hot", type: "text", scope: "view", viewId: "v3", version: 1, options: [] } });
    expect(screen.queryByText("Fill automatically")).toBeNull();
  });
});
