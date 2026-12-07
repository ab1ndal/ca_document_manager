// @vitest-environment jsdom
// The Person team picker (people-directory Task 9): keyboard and mouse flows in the grid's popup
// editor, the team chips, the inactive switch, unnamed members, ARIA, and the colDef keys.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { PersonCellEditor, TeamCell } from "../PersonPicker.jsx";
import { internalColumn, fromEditor } from "../internalColumnDef.js";
import { peopleMap } from "@/lib/people";

afterEach(cleanup);

const ES = "e00000000001";
const AZ = "e00000000002";
const JB = "e00000000003";
const LF = "e00000000004";
const UN = "e00000000005";
const HDR = "e00000000006";
const PEOPLE = [
  { id: ES, kind: "staff", name: "Eleanor Siow", initials: "ES", status: "active" },
  { id: AZ, kind: "outside_person", name: "Ana Zhou", initials: "AZ", company: "Schuff", status: "active" },
  { id: JB, kind: "staff", name: "Jay Bell", initials: "JB", status: "inactive" },
  { id: LF, kind: "staff", name: "Lou Former", initials: "LF", status: "former" },
  { id: UN, kind: "staff", name: "", initials: "", status: "active" },
  { id: HDR, kind: "company", name: "HDR", initials: "HDR", status: "active" },
];
const ENGR = { id: "engr", key: "nya:engr", name: "Engr", type: "person", scope: "project" };

function editor({ value = null, canSeeInactive = false, canManage = false, eventKey, people = PEOPLE, onOpenSetup } = {}) {
  const onValueChange = vi.fn();
  const api = { stopEditing: vi.fn(), tabToNextCell: vi.fn(), tabToPreviousCell: vi.fn() };
  const context = {
    internalPeople: peopleMap(people),
    personPicker: { people, canSeeInactive, canManage, loading: false, error: null, reload: vi.fn(), onOpenSetup },
  };
  render(<PersonCellEditor value={value} onValueChange={onValueChange} api={api} context={context} colDef={{ context: { internal: ENGR } }} eventKey={eventKey} />);
  return { onValueChange, api };
}
const input = () => screen.getByRole("combobox");
const key = (k, extra = {}) => fireEvent.keyDown(input(), { key: k, ...extra });
const type = (text) => fireEvent.change(input(), { target: { value: text } });
const lastValue = (fn) => fn.mock.calls[fn.mock.calls.length - 1]?.[0];

describe("PersonCellEditor keyboard", () => {
  it("type, arrow and Enter add the highlighted person; Done saves the team in order", () => {
    const { onValueChange, api } = editor({ value: [JB] });
    type("es");
    key("ArrowDown");
    key("Enter");
    type("az");
    key("Enter");
    // the old member is still first; take him off to get [ES, AZ]
    fireEvent.click(screen.getByRole("button", { name: "Remove Jay Bell from the team" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(lastValue(onValueChange)).toEqual({ team: [ES, AZ], allowInactive: false });
    expect(api.stopEditing).toHaveBeenCalledWith(false);
  });

  it("Ctrl+Enter saves; Enter never ends editing", () => {
    const { onValueChange, api } = editor();
    type("es");
    key("Enter");
    expect(api.stopEditing).not.toHaveBeenCalled();
    key("Enter", { ctrlKey: true });
    expect(lastValue(onValueChange)).toEqual({ team: [ES], allowInactive: false });
    expect(api.stopEditing).toHaveBeenCalledWith(false);
  });

  it("Tab never saves: it moves through the picker and wraps inside it", () => {
    const { api } = editor({ value: [ES, AZ] });
    key("Tab");
    key("Tab", { shiftKey: true });
    expect(api.stopEditing).not.toHaveBeenCalled();
    // every control is a Tab stop: Make lead, Remove, Cancel, Done
    const makeLead = screen.getByRole("button", { name: "Make Ana Zhou the lead" });
    expect(makeLead.getAttribute("tabindex")).not.toBe("-1");
    const done = screen.getByRole("button", { name: "Done" });
    done.focus();
    fireEvent.keyDown(done, { key: "Tab" });
    const first = screen.getAllByRole("button")[0];
    expect(document.activeElement).toBe(first);
    fireEvent.keyDown(first, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(done);
    expect(api.stopEditing).not.toHaveBeenCalled();
  });

  it("from a chip button: Enter makes the lead, Ctrl+Enter saves, Escape cancels", () => {
    const { onValueChange, api } = editor({ value: [ES, AZ] });
    const makeLead = screen.getByRole("button", { name: "Make Ana Zhou the lead" });
    makeLead.focus();
    fireEvent.click(makeLead); // what Enter on a focused button does
    expect(lastValue(onValueChange)).toEqual({ team: [AZ, ES], allowInactive: false });
    const remove = screen.getByRole("button", { name: "Remove Eleanor Siow from the team" });
    fireEvent.keyDown(remove, { key: "Enter", ctrlKey: true });
    expect(api.stopEditing).toHaveBeenCalledWith(false);
    expect(api.tabToNextCell).not.toHaveBeenCalled();
    fireEvent.keyDown(remove, { key: "Escape" });
    expect(api.stopEditing).toHaveBeenCalledWith(true);
  });

  it("Escape cancels and sends nothing", () => {
    const { onValueChange, api } = editor({ value: [ES] });
    type("az");
    key("Enter");
    key("Escape");
    expect(api.stopEditing).toHaveBeenCalledWith(true);
    // the grid cancels: the value it read is never sent
    expect(api.stopEditing).not.toHaveBeenCalledWith(false);
    expect(onValueChange).toHaveBeenCalledTimes(1);
  });

  it("an unchanged list sends nothing", () => {
    const { onValueChange, api } = editor({ value: [ES, AZ] });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(onValueChange).not.toHaveBeenCalled();
    expect(api.stopEditing).toHaveBeenCalledWith(false);
  });

  it("Backspace on an empty search removes the last chip", () => {
    const { onValueChange } = editor({ value: [ES, AZ] });
    key("Backspace");
    expect(lastValue(onValueChange)).toEqual({ team: [ES], allowInactive: false });
    expect(screen.getAllByRole("status").map((n) => n.textContent).join(" ")).toContain("Ana Zhou removed");
  });

  it("a typed key that opened the editor starts the search", () => {
    editor({ eventKey: "a" });
    expect(input().value).toBe("a");
  });
});

describe("PersonCellEditor mouse and chips", () => {
  it("a click on an option adds that person; Done saves the list", () => {
    const { onValueChange, api } = editor();
    fireEvent.click(screen.getByRole("option", { name: /Ana Zhou/ }));
    fireEvent.click(screen.getByRole("option", { name: /Eleanor Siow/ }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(lastValue(onValueChange)).toEqual({ team: [AZ, ES], allowInactive: false });
    expect(api.stopEditing).toHaveBeenCalledWith(false);
  });

  it("the first chip says Lead; Make lead reorders and is announced", () => {
    const { onValueChange } = editor({ value: [ES, AZ] });
    const team = screen.getByRole("list", { name: "Team, lead first" });
    expect(within(team).getAllByRole("listitem")[0].textContent).toContain("Lead");
    expect(screen.queryByRole("button", { name: "Make Eleanor Siow the lead" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Make Ana Zhou the lead" }));
    expect(lastValue(onValueChange)).toEqual({ team: [AZ, ES], allowInactive: false });
    expect(screen.getAllByRole("status").map((n) => n.textContent).join(" ")).toContain("Ana Zhou is now the lead");
  });

  it("Clear team empties it (a save clears the cell)", () => {
    const { onValueChange } = editor({ value: [ES] });
    fireEvent.click(screen.getByRole("button", { name: "Clear team" }));
    expect(lastValue(onValueChange)).toEqual({ team: null, allowInactive: false });
    expect(fromEditor(ENGR, lastValue(onValueChange))).toBeNull();
  });

  it("aria-selected follows team membership, not the highlight", () => {
    editor({ value: [AZ] });
    const az = screen.getByRole("option", { name: /Ana Zhou/ });
    const es = screen.getByRole("option", { name: /Eleanor Siow/ });
    expect(az.getAttribute("aria-selected")).toBe("true");
    expect(es.getAttribute("aria-selected")).toBe("false");
  });

  it("ARIA: combobox with an always-open multi-select listbox", () => {
    editor();
    const box = input();
    expect(box.getAttribute("aria-expanded")).toBe("true");
    const list = document.getElementById(box.getAttribute("aria-controls"));
    expect(list.getAttribute("role")).toBe("listbox");
    expect(list.getAttribute("aria-multiselectable")).toBe("true");
    expect(box.getAttribute("aria-activedescendant")).toBeTruthy();
    expect(screen.getByText("Enter adds or removes · Tab reaches the team and buttons · Ctrl+Enter saves · Esc cancels")).toBeTruthy();
  });

  it("a team holds up to 8 people", () => {
    const many = Array.from({ length: 9 }, (_, i) => ({ id: `f0000000000${i}`, kind: "outside_person", name: `Person ${i}`, initials: `P${i}`, status: "active" }));
    const { onValueChange } = editor({ people: many, value: many.slice(0, 8).map((p) => p.id) });
    expect(screen.getByText("A team holds up to 8 people")).toBeTruthy();
    fireEvent.click(screen.getByRole("option", { name: /Person 8/ }));
    expect(onValueChange).not.toHaveBeenCalled();
  });
});

describe("Inactive people and invited members", () => {
  it("the switch is hidden for Staff and inactive people are not offered", () => {
    editor({ canSeeInactive: false });
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByRole("option", { name: /Jay Bell/ })).toBeNull();
    expect(screen.queryByRole("option", { name: /Lou Former/ })).toBeNull();
  });

  it("with the switch on, inactive and left people appear in their group and picking one sends allowInactive", () => {
    const { onValueChange } = editor({ canSeeInactive: true, canManage: true });
    fireEvent.click(screen.getByRole("switch", { name: "Show inactive / former" }));
    const group = screen.getByRole("group", { name: "Inactive & former - assigning is recorded" });
    expect(within(group).getByRole("option", { name: /Jay Bell/ }).textContent).toContain("Inactive");
    expect(within(group).getByRole("option", { name: /Lou Former/ }).textContent).toContain("Left NYA");
    fireEvent.click(within(group).getByRole("option", { name: /Jay Bell/ }));
    expect(lastValue(onValueChange)).toEqual({ team: [JB], allowInactive: true });
  });

  it("someone already inactive on the team needs no allowInactive", () => {
    const { onValueChange } = editor({ value: [JB], canSeeInactive: true });
    fireEvent.click(screen.getByRole("option", { name: /Ana Zhou/ }));
    expect(lastValue(onValueChange)).toEqual({ team: [JB, AZ], allowInactive: false });
  });

  it("unnamed members are never offered; managers see the footnote", () => {
    const onOpenSetup = vi.fn();
    editor({ canManage: true, onOpenSetup });
    expect(screen.getAllByRole("option").map((o) => o.textContent).join("|")).not.toMatch(/Invited member/);
    fireEvent.click(screen.getByRole("button", { name: "1 invited member needs a name before they can be assigned - Project setup" }));
    expect(onOpenSetup).toHaveBeenCalled();
  });

  it("Staff see no footnote", () => {
    editor({ canManage: false });
    expect(screen.queryByText(/invited member/)).toBeNull();
  });

  it("an empty project list sends PMs to Project setup", () => {
    const onOpenSetup = vi.fn();
    editor({ people: [], canManage: true, onOpenSetup });
    expect(screen.getByText("No one is on this project's people list yet.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Add people on Project setup" }));
    expect(onOpenSetup).toHaveBeenCalled();
  });
});

describe("Person column definition", () => {
  const field = { key: ENGR.key, label: "Engr", type: "nya-person", internal: ENGR, enabled: true };
  const col = internalColumn(field, true);

  it("is a popup editor in the grid's own popup layer", () => {
    expect(col.cellEditor).toBe(PersonCellEditor);
    expect(col.cellEditorPopup).toBe(true);
    expect(col.editable({ colDef: col, data: { id: "r1" }, context: { canEditInternal: true } })).toBe(true);
  });

  it("enter on a failed person cell retries, not opens the editor", () => {
    const onRetryInternal = vi.fn();
    const event = { type: "keydown", key: "Enter", preventDefault: vi.fn() };
    const handled = col.suppressKeyboardEvent({ event, colDef: col, data: { id: "r1", _editState: { [ENGR.key]: "failed" } }, context: { onRetryInternal } });
    expect(handled).toBe(true);
    expect(onRetryInternal).toHaveBeenCalledWith("r1", ENGR);
  });

  it("the grid leaves Enter / Tab / Escape / arrows to an open editor, and only then", () => {
    for (const k of ["Enter", "Tab", "Escape", "ArrowDown", "ArrowUp"]) {
      expect(col.suppressKeyboardEvent({ editing: true, event: { type: "keydown", key: k }, colDef: col, data: { id: "r1" }, context: {} })).toBe(true);
    }
    expect(col.suppressKeyboardEvent({ editing: false, event: { type: "keydown", key: "Enter" }, colDef: col, data: { id: "r1" }, context: {} })).toBe(false);
  });

  it("the editor's value is the id list (allowInactive rides beside it)", () => {
    expect(fromEditor(ENGR, { team: [ES], allowInactive: true })).toEqual([ES]);
    expect(fromEditor(ENGR, [ES])).toEqual([ES]);
  });
});

describe("TeamCell", () => {
  const map = peopleMap(PEOPLE);

  it("chips in order, the whole team in sr-only text with markers, no ids", () => {
    const { container } = render(<TeamCell value={[ES, AZ, JB, LF]} map={map} />);
    const sr = container.querySelector(".sr-only").textContent;
    expect(sr).toBe("Team: Eleanor Siow (lead), Ana Zhou, Jay Bell (inactive), Lou Former (left NYA)");
    expect(container.textContent).toContain("+1");
    for (const id of [ES, AZ, JB, LF]) expect(container.innerHTML).not.toContain(id);
  });

  it("an unknown id shows Unknown person, never the id", () => {
    const { container } = render(<TeamCell value={["ffffffffffff"]} map={map} />);
    expect(container.textContent).toContain("Unknown person");
    expect(container.innerHTML).not.toContain("ffffffffffff");
  });
});
