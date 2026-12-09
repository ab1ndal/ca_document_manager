// @vitest-environment jsdom
// Smoke render of the shared condition editor and Try-it panel (static markup only — no DOM
// test setup): every control is labelled and no id reaches the page. Behaviour lives in
// lib/conditions.js and lib/views.js and is tested there.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ConditionEditor from "../ConditionEditor.jsx";
import TryItPanel from "../TryItPanel.jsx";

const UUID_RE = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const INC_FIELD = "743dfa2d-1111-4222-8333-944455556666";
const OPT3 = "75373abc-3333-4222-8333-944455556666";
const OPT_GONE = "75373abc-5555-4222-8333-944455556666";
const PERSON = "a1b2c3d4-0000-4000-8000-000000000000";

const SCHEMA = {
  fields: [
    { key: "status", name: "Status", valueKind: "status", operators: ["in"] },
    { key: INC_FIELD, name: "Increment", valueKind: "options", operators: ["in", "has_value", "is_empty", "has_tag"], options: [{ id: OPT3, name: "INC 3" }] },
    { key: "assignedTo", name: "Assigned to", valueKind: "people", operators: ["in", "is_empty"] },
    { key: "dueDate", name: "Due date", valueKind: "date", operators: ["overdue", "within_next_days", "before"] },
    { key: "title", name: "Title", valueKind: "text", operators: ["contains", "has_tag"] },
  ],
  statusGroups: [{ name: "Open", statuses: [{ id: "open", name: "Open" }] }],
  tagSets: [{ id: "inc", name: "INC", from: 1, to: 6 }],
  people: [{ id: PERSON, name: "Pat Lee" }],
  connection: { ref: "connection", name: "The connected ACC account" },
};

const COND = {
  v: 1,
  kind: "rfi",
  root: {
    all: [
      { field: "status", op: "in", values: ["open"] },
      { field: "assignedTo", op: "in", values: [{ ref: "connection" }, { person: PERSON }] },
      {
        any: [
          { field: INC_FIELD, op: "in", values: [OPT3, OPT_GONE] },
          { field: "title", op: "has_tag", tag: "inc", match: "clean", values: [3] },
          { field: "title", op: "contains", values: ["roof"] },
          { field: "dueDate", op: "within_next_days", value: 7 },
          { field: "c0ffee00-aaaa-4bbb-8ccc-dddddddddddd", op: "in", values: [] },
        ],
      },
    ],
  },
};

const visibleText = (html) => html.replace(/<[^>]+>/g, " ");

describe("ConditionEditor markup", () => {
  it("renders rows by name with labelled controls and no ids", () => {
    const html = renderToStaticMarkup(<ConditionEditor value={COND} schema={SCHEMA} onChange={() => {}} label="Filter" />);
    expect(visibleText(html)).not.toMatch(UUID_RE);
    expect(html).not.toMatch(new RegExp(`aria-label="[^"]*${OPT3}`));
    for (const text of ["Remove condition", "Field for condition 1", "Values for condition 1", "Group 1", "Add condition", "Add group", "Remove group"]) {
      expect(html).toContain(text);
    }
    expect(html).toContain("The connected ACC account");
    expect(html).toContain("1 value is no longer known");
    expect(html).toContain("“roof”");
    expect(html).toContain("Unnamed field");
  });

  it("shows the requireLeaf check and the read-only text", () => {
    const empty = renderToStaticMarkup(<ConditionEditor value={null} schema={SCHEMA} onChange={() => {}} requireLeaf />);
    expect(empty).toContain("Add at least one condition");
    const ro = renderToStaticMarkup(<ConditionEditor value={COND} schema={SCHEMA} readOnly />);
    expect(ro).toContain("Status is any of Open");
    expect(visibleText(ro)).not.toMatch(UUID_RE);
  });
});

const FLAT = {
  v: 1,
  kind: "rfi",
  root: {
    any: [
      { field: "status", op: "in", values: ["open"] },
      { field: "title", op: "has_tag", tag: "inc", match: "clean", values: [3] },
    ],
  },
};

describe("ConditionEditor flat mode", () => {
  afterEach(cleanup);

  it("shows a flat rule as one switch and rows, with no group controls", () => {
    const html = renderToStaticMarkup(<ConditionEditor value={FLAT} schema={SCHEMA} onChange={() => {}} label="Filter" />);
    const text = visibleText(html).replace(/\s+/g, " ");
    expect(text).toContain("Show RFIs that match");
    expect(text).toContain("of these conditions:");
    expect(html).toContain("Advanced: groups");
    for (const gone of ["Add group", "Remove group", "Group 1", "None of"]) expect(html).not.toContain(gone);
    // one tag set: the row needs no tag-set select
    expect(html).not.toContain("Tag for condition");
    expect(html).toContain("How the tag must match, condition 2");
  });

  it("keeps the tag-set select when the project has several tag sets", () => {
    const schema = { ...SCHEMA, tagSets: [...SCHEMA.tagSets, { id: "ph", name: "PH", from: 1, to: 4 }] };
    const html = renderToStaticMarkup(<ConditionEditor value={FLAT} schema={schema} onChange={() => {}} />);
    expect(html).toContain("Tag for condition 2");
  });

  it("opens a nested stored rule with Advanced: groups on and locked", () => {
    render(<ConditionEditor value={COND} schema={SCHEMA} onChange={() => {}} label="Filter" />);
    const sw = screen.getByRole("switch", { name: "Advanced: groups" });
    expect(sw.getAttribute("aria-checked")).toBe("true");
    expect(sw.disabled).toBe(true);
    expect(screen.getAllByText("Add group").length).toBeGreaterThan(0);
  });

  it("treats a None of root as advanced", () => {
    const none = { ...FLAT, root: { none: FLAT.root.any } };
    render(<ConditionEditor value={none} schema={SCHEMA} onChange={() => {}} />);
    expect(screen.getByRole("switch", { name: "Advanced: groups" }).getAttribute("aria-checked")).toBe("true");
  });

  it("round trip: showing the editor and flipping the switch never change the rule", () => {
    const before = JSON.stringify(FLAT);
    const onChange = vi.fn();
    render(<ConditionEditor value={FLAT} schema={SCHEMA} onChange={onChange} />);
    const sw = screen.getByRole("switch", { name: "Advanced: groups" });
    expect(sw.getAttribute("aria-checked")).toBe("false");
    expect(screen.queryByText("Add group")).toBeNull();
    fireEvent.click(sw);
    expect(sw.getAttribute("aria-checked")).toBe("true");
    expect(screen.getByText("Add group")).toBeTruthy();
    fireEvent.click(sw);
    expect(screen.queryByText("Add group")).toBeNull();
    expect(onChange).not.toHaveBeenCalled();
    expect(JSON.stringify(FLAT)).toBe(before);
  });

  it("read-only shows no switch, and the choice does not survive a read-only showing", () => {
    const { rerender } = render(<ConditionEditor value={FLAT} schema={SCHEMA} onChange={() => {}} />);
    fireEvent.click(screen.getByRole("switch", { name: "Advanced: groups" }));
    expect(screen.getByRole("switch", { name: "Advanced: groups" }).getAttribute("aria-checked")).toBe("true");
    rerender(<ConditionEditor value={FLAT} schema={SCHEMA} onChange={() => {}} readOnly />);
    expect(screen.queryByRole("switch", { name: "Advanced: groups" })).toBeNull();
    rerender(<ConditionEditor value={FLAT} schema={SCHEMA} onChange={() => {}} />);
    expect(screen.getByRole("switch", { name: "Advanced: groups" }).getAttribute("aria-checked")).toBe("false");
  });

  it("an edit in flat mode keeps the rest of the rule as it was", () => {
    const onChange = vi.fn();
    render(<ConditionEditor value={FLAT} schema={SCHEMA} onChange={onChange} />);
    fireEvent.click(screen.getByText("Add condition"));
    const next = onChange.mock.calls[0][0];
    expect(next.root.any.slice(0, 2)).toEqual(FLAT.root.any);
    expect(next.root.any[2]).toEqual({ field: null, op: null });
  });
});

describe("TryItPanel markup", () => {
  it("shows the idle text when there is nothing to try", () => {
    const html = renderToStaticMarkup(<TryItPanel api={{ post: () => new Promise(() => {}) }} target="filter" body={null} />);
    expect(html).toContain("Try it");
    expect(html).toContain("Add a condition to see which RFIs it matches.");
  });
});
