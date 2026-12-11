// NYA column defs and cells: editors by type, filter / sort on shown text, editability by
// permission / cache / cut notes, retry on Enter / F2, cell states in words.
import React from "react";
import { describe, it, expect, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { fromEditor, internalColumn, internalEditable } from "../internal/internalColumnDef.js";
import InternalCell from "../internal/InternalCell.jsx";
import { EDIT_HELP, HEADER_TIP_EDIT, HEADER_TIP_READ } from "@/lib/internalEditing";

const STATUS = {
  id: "status", key: "nya:status", name: "NYA status", type: "choice",
  options: [{ id: "o2", label: "Open" }, { id: "o10", label: "In review" }, { id: "o1", label: "Old", retired: true }],
};
const YESNO = { id: "crit", key: "nya:crit", name: "Critical", type: "yesno" };
const NOTES = { id: "notes", key: "nya:notes", name: "Addl Notes", type: "notes" };
const field = (c) => ({ key: c.key, label: c.name, type: `nya-${c.type}`, internal: c, enabled: true });
const ctx = (extra = {}) => ({ canEditInternal: true, readOnlyInternal: false, ...extra });

describe("internalColumn", () => {
  it("header filter matches the shown label and Yes/No words, never ids", () => {
    const c = internalColumn(field(STATUS), true);
    expect(c.filterValueGetter({ data: { "nya:status": "o10" } })).toBe("In review");
    const y = internalColumn(field(YESNO), true);
    expect(y.filterValueGetter({ data: { "nya:crit": true } })).toBe("Yes");
    expect(y.filterValueGetter({ data: {} })).toBe("");
  });

  it("a Choice column sorts by option order, not by id", () => {
    const c = internalColumn(field(STATUS), true);
    const sorted = ["o10", "o2", null].sort((a, b) => c.comparator(a, b, null, null, false));
    expect(sorted).toEqual(["o2", "o10", null]);
  });

  it("Yes/No offers blank / Yes / No as a select (never a checkbox toggle)", () => {
    const y = internalColumn(field(YESNO), true);
    expect(y.cellEditor).toBe("agSelectCellEditor");
    expect(y.cellEditorParams.values).toEqual(["", true, false]);
    expect(y.cellEditorParams.values.map(y.cellEditorParams.formatValue)).toEqual(["—", "Yes", "No"]);
  });

  it("the choice editor lists labels; a retired option only while it is the value", () => {
    const c = internalColumn(field(STATUS), true);
    const p = c.cellEditorParams({ value: null });
    expect(p.values).toEqual(["", "o2", "o10"]);
    expect(p.values.map(p.formatValue)).toEqual(["— None —", "Open", "In review"]);
    expect(c.cellEditorParams({ value: "o1" }).values).toContain("o1");
  });

  it("notes: popup editor up to 10,000 characters, a 3-line cell", () => {
    const n = internalColumn(field(NOTES), true);
    expect(n.cellEditorPopup).toBe(true);
    expect(n.cellEditorParams.maxLength).toBe(10000);
    expect(n.cellRendererParams.clamp).toBe(3);
  });

  it("header tooltip by permission", () => {
    expect(internalColumn(field(NOTES), true).headerTooltip).toBe(HEADER_TIP_EDIT);
    expect(internalColumn(field(NOTES), false).headerTooltip).toBe(HEADER_TIP_READ);
    expect(EDIT_HELP).toContain("One click on an NYA cell (tinted, with a pencil) edits it (typing or Enter does too); Tab saves and moves on.");
    expect(EDIT_HELP).toContain("Double-click a row (or press Enter on another cell) to open the full RFI.");
    expect(EDIT_HELP).toContain("A shortened note opens with a click, Enter or F2 (typing doesn't edit it).");
    expect(HEADER_TIP_EDIT).toContain("Enter or F2");
    expect(HEADER_TIP_EDIT).not.toContain("double-click");
  });

  it("header: a pencil and 'editable' for screen readers only when the user can edit", () => {
    const Editable = internalColumn(field(NOTES), true).headerComponentParams.innerHeaderComponent;
    const ReadOnly = internalColumn(field(NOTES), false).headerComponentParams.innerHeaderComponent;
    const on = renderToStaticMarkup(<Editable displayName="Addl Notes" />);
    expect(on).toContain("<svg");
    expect(on).toMatch(/class="sr-only">editable</);
    const off = renderToStaticMarkup(<ReadOnly displayName="Addl Notes" />);
    expect(off).not.toContain("<svg");
    expect(off).not.toContain("editable");
    expect(internalColumn(field(NOTES), false).headerClass).toBe("nya-header");
  });
});

describe("internalEditable", () => {
  const colDef = internalColumn(field(NOTES), true);
  const data = { id: "r1" };
  it("needs edit_internal, a fresh load and a whole note", () => {
    expect(internalEditable({ colDef, data, context: ctx() })).toBe(true);
    expect(internalEditable({ colDef, data, context: ctx({ canEditInternal: false }) })).toBe(false);
    expect(internalEditable({ colDef, data, context: ctx({ readOnlyInternal: true }) })).toBe(false);
    expect(internalEditable({ colDef, data: { id: "r1", _internalTrunc: ["nya:notes"] }, context: ctx() })).toBe(false);
  });
});

describe("editor values", () => {
  it("blank select / date values clear the cell", () => {
    expect(fromEditor(STATUS, "")).toBeNull();
    expect(fromEditor(YESNO, false)).toBe(false);
    expect(fromEditor(NOTES, "")).toBe("");
  });
});

describe("Enter or F2 on a failed cell retries", () => {
  it("calls retry and keeps the grid from opening an editor", () => {
    const colDef = internalColumn(field(NOTES), true);
    const onRetryInternal = vi.fn();
    const event = { type: "keydown", key: "F2", preventDefault: vi.fn() };
    const handled = colDef.suppressKeyboardEvent({ event, colDef, data: { id: "r1", _editState: { "nya:notes": "failed" } }, context: { onRetryInternal } });
    expect(handled).toBe(true);
    expect(onRetryInternal).toHaveBeenCalledWith("r1", NOTES);
    expect(colDef.suppressKeyboardEvent({ event, colDef, data: { id: "r1" }, context: { onRetryInternal } })).toBe(false);
  });
});

describe("InternalCell", () => {
  const render = (colDef, data, extra = {}) =>
    renderToStaticMarkup(<InternalCell value={data[colDef.field]} data={data} colDef={colDef} context={ctx()} {...colDef.cellRendererParams} {...extra} />);

  it("a 10,000-character note is a clamped cell with the full text on hover", () => {
    const colDef = internalColumn(field(NOTES), true);
    const long = "x".repeat(10000);
    const html = render(colDef, { id: "r1", "nya:notes": long });
    expect(html).toContain("line-clamp-3");
    expect(html).toContain(`title="${long}`);
  });

  it("shows labels, Not saved with Retry, and the conflict mark", () => {
    const colDef = internalColumn(field(STATUS), true);
    expect(render(colDef, { id: "r1", "nya:status": "o10" })).toContain("In review");
    const failed = render(colDef, { id: "r1", "nya:status": "o2", _editState: { "nya:status": "failed" } });
    expect(failed).toContain("Not saved");
    expect(failed).toContain("Retry");
    expect(render(colDef, { id: "r1", _editState: { "nya:status": "conflict" } })).toContain("Your change wasn&#x27;t saved");
  });

  it("a cut note says so; an earlier-round value is marked", () => {
    const colDef = internalColumn(field(NOTES), true);
    const html = render(colDef, { id: "r1", "nya:notes": "abc", _internalTrunc: ["nya:notes"], _earlierRound: ["nya:notes"] });
    expect(html).toContain("abc…");
    expect(html).toContain("Earlier round");
    expect(html).toContain("click (or press Enter or F2) to edit the full text. Typing doesn"); // editable
    const readOnly = render(colDef, { id: "r1", "nya:notes": "abc", _internalTrunc: ["nya:notes"] }, { context: { canEditInternal: false } });
    expect(readOnly).toContain("open the RFI to read the full text");
    expect(readOnly).not.toContain("F2");
  });
});
