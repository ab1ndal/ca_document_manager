import { describe, it, expect } from "vitest";
import { UUID_SOURCE } from "../fieldCatalog.js";
import {
  GROUP_WORDS,
  OP_WORDS,
  emptyCondition,
  nodeGroup,
  addLeaf,
  addGroup,
  removeNode,
  updateLeaf,
  setGroupOp,
  operatorsFor,
  clientErrors,
  leafText,
} from "../conditions.js";

const UUID_RE = new RegExp(UUID_SOURCE, "i");
const INC_FIELD = "743dfa2d-1111-4222-8333-944455556666";
const OPT3 = "75373abc-3333-4222-8333-944455556666";
const OPT_UNNAMED = "75373abc-4444-4222-8333-944455556666";
const OPT_GONE = "75373abc-5555-4222-8333-944455556666";
const HIDDEN_FIELD = "c0ffee00-aaaa-4bbb-8ccc-dddddddddddd";
const PERSON = "PERSON1";

const SCHEMA = {
  fields: [
    { key: "status", name: "Status", valueKind: "status", operators: ["in"] },
    {
      key: INC_FIELD,
      name: "Increment",
      valueKind: "options",
      operators: ["in", "has_value", "is_empty", "has_tag"],
      options: [
        { id: OPT3, name: "INC 3" },
        { id: OPT_UNNAMED, name: "" },
      ],
    },
    { key: "rfiTypeId", name: OPT3, valueKind: "options", operators: ["in"], options: [] },
    { key: "assignedTo", name: "Assigned to", valueKind: "people", operators: ["in", "is_empty"] },
    {
      key: "dueDate",
      name: "Due date",
      valueKind: "date",
      operators: ["overdue", "within_next_days", "within_last_days", "more_than_days_ago", "before", "after", "is_empty"],
    },
    { key: "daysOpen", name: "Days open", valueKind: "number", operators: ["more_than", "at_most"] },
    { key: "title", name: "Title", valueKind: "text", operators: ["contains", "has_tag"] },
  ],
  statusGroups: [
    { name: "Open", statuses: [{ id: "open", name: "Open" }, { id: "openRev1", name: "Open (Rev. 1)" }] },
    { name: "Closed", statuses: [{ id: "closed", name: "Closed" }] },
  ],
  tagSets: [{ id: "inc", name: "INC", from: 1, to: 6 }],
  people: [{ id: PERSON, name: "Pat Lee" }],
  connection: { ref: "connection", name: "The connected ACC account" },
};

const leaf = (field, op, extra = {}) => ({ field, op, ...extra });
const cond = (root) => ({ v: 1, kind: "rfi", root });

describe("words", () => {
  it("has the group and operator words", () => {
    expect(GROUP_WORDS).toEqual({ all: "All of", any: "Any of", none: "None of" });
    expect(OP_WORDS.in).toBe("is any of");
    expect(OP_WORDS.within_next_days).toBe("is within the next … days");
    expect(OP_WORDS.has_tag.other).toBe("has a different {Tag} tag");
  });
});

describe("tree edits", () => {
  it("emptyCondition is an empty All-of group", () => {
    expect(emptyCondition()).toEqual({ v: 1, kind: "rfi", root: { all: [] } });
    expect(emptyCondition()).not.toBe(emptyCondition());
  });

  it("nodeGroup reads a group and returns null for a leaf", () => {
    expect(nodeGroup({ any: [1], label: "x" })).toEqual({ op: "any", children: [1] });
    expect(nodeGroup(leaf("status", "in"))).toBeNull();
  });

  it("adds a blank leaf and a group without changing the input", () => {
    const c0 = emptyCondition();
    const frozen = JSON.stringify(c0);
    const c1 = addLeaf(c0, []);
    expect(JSON.stringify(c0)).toBe(frozen);
    expect(c1.root.all).toEqual([{ field: null, op: null }]);
    const c2 = addGroup(c1, [], "any");
    expect(c2.root.all[1]).toEqual({ any: [] });
    const c3 = addLeaf(c2, [1]);
    expect(c3.root.all[1].any).toHaveLength(1);
    expect(c2.root.all[1].any).toHaveLength(0);
    expect(c3.root.all[0]).toBe(c2.root.all[0]); // untouched siblings are shared
  });

  it("updates a leaf, removes a node and switches a group's op (keeping its label)", () => {
    const c = cond({ all: [leaf("status", "in", { values: ["open"] }), { any: [leaf("title", "contains")], label: "L" }] });
    const u = updateLeaf(c, [1, 0], { values: ["x"] });
    expect(u.root.all[1].any[0]).toEqual({ field: "title", op: "contains", values: ["x"] });
    expect(c.root.all[1].any[0].values).toBeUndefined();
    const r = removeNode(c, [0]);
    expect(r.root.all).toHaveLength(1);
    expect(c.root.all).toHaveLength(2);
    const s = setGroupOp(c, [1], "none");
    expect(s.root.all[1]).toEqual({ none: [leaf("title", "contains")], label: "L" });
    expect(setGroupOp(c, [], "any").root.any).toHaveLength(2);
    expect(c.root.all).toBeDefined();
  });

  it("refuses paths that do not exist and removing the root", () => {
    const c = emptyCondition();
    expect(() => addLeaf(c, [3])).toThrow();
    expect(() => removeNode(c, [])).toThrow();
    expect(() => updateLeaf(addGroup(c, [], "all"), [0], { op: "in" })).toThrow();
  });
});

describe("operatorsFor", () => {
  it("returns the schema's operators per field, nothing for unknown fields", () => {
    expect(operatorsFor("status", SCHEMA)).toEqual(["in"]);
    expect(operatorsFor("title", SCHEMA)).toEqual(["contains", "has_tag"]);
    expect(operatorsFor("daysOpen", SCHEMA)).toEqual(["more_than", "at_most"]);
    expect(operatorsFor("nope", SCHEMA)).toEqual([]);
    expect(operatorsFor("status", null)).toEqual([]);
  });

  it("drops operators this app has no words for", () => {
    const schema = { fields: [{ key: "x", name: "X", operators: ["in", "future_op"] }] };
    expect(operatorsFor("x", schema)).toEqual(["in"]);
  });
});

describe("clientErrors", () => {
  const messages = (c, opts) => clientErrors(c, SCHEMA, opts).map((e) => e.message);

  it("accepts an empty view filter but not when a rule is required", () => {
    expect(clientErrors(emptyCondition(), SCHEMA)).toEqual([]);
    expect(clientErrors(emptyCondition(), SCHEMA, { requireLeaf: true })).toEqual([
      { path: [], message: "Add at least one condition" },
    ]);
  });

  it("limits depth, rules and values", () => {
    let deep = leaf("status", "in", { values: ["open"] });
    for (let i = 0; i < 5; i++) deep = { all: [deep] };
    expect(messages(cond(deep))).toContain("Groups can be nested at most 4 deep");
    let ok = leaf("status", "in", { values: ["open"] });
    for (let i = 0; i < 4; i++) ok = { all: [ok] };
    expect(messages(cond(ok))).toEqual([]);

    const many = Array.from({ length: 51 }, () => leaf("status", "in", { values: ["open"] }));
    expect(messages(cond({ all: many }))).toEqual(["A condition can have at most 50 rules"]);
    expect(messages(cond({ all: many.slice(0, 50) }))).toEqual([]);

    const values = Array.from({ length: 201 }, (_, i) => `s${i}`);
    expect(clientErrors(cond({ all: [leaf("status", "in", { values })] }), SCHEMA)).toEqual([
      { path: [0], message: "Status: at most 200 values" },
    ]);
  });

  it("checks fields, operators and values with field names", () => {
    expect(messages(cond({ all: [{ field: null, op: null }] }))).toEqual(["Choose a field"]);
    expect(messages(cond({ all: [leaf("status", "contains", { values: ["x"] })] }))).toEqual([
      "Status: choose what to check",
    ]);
    expect(messages(cond({ all: [leaf("dueDate", "within_next_days")] }))).toEqual([
      "Due date: 'within next days' needs a number of days",
    ]);
    expect(messages(cond({ all: [leaf("dueDate", "within_next_days", { value: -1 })] }))).toEqual([
      "Due date: 'within next days' needs a number of days",
    ]);
    expect(messages(cond({ all: [leaf("dueDate", "before", { value: "2026-13-40" })] }))).toEqual([
      "Due date: 'before' needs a date",
    ]);
    expect(messages(cond({ all: [leaf("dueDate", "after", { value: "2026-12-01" })] }))).toEqual([]);
    expect(messages(cond({ all: [leaf("status", "in", { values: [] })] }))).toEqual([
      "Status: choose at least one value",
    ]);
    expect(messages(cond({ all: [leaf("dueDate", "overdue")] }))).toEqual([]);
    expect(messages(cond({ all: [leaf(HIDDEN_FIELD, "in", { values: ["x"] })] }))).toEqual([]);
  });

  it("checks tag sets and their value range", () => {
    expect(messages(cond({ all: [leaf("title", "has_tag", { tag: "inc", values: [3], match: "clean" })] }))).toEqual([]);
    expect(messages(cond({ all: [leaf("title", "has_tag", { tag: "inc", match: "none" })] }))).toEqual([]);
    expect(messages(cond({ all: [leaf("title", "has_tag", { tag: "gone", values: [3], match: "clean" })] }))).toEqual([
      "Title: that tag set no longer exists",
    ]);
    expect(messages(cond({ all: [leaf("title", "has_tag", { tag: "inc", values: [7], match: "any" })] }))).toEqual([
      "Title: INC tags go from 1 to 6",
    ]);
    expect(messages(cond({ all: [leaf("title", "has_tag", { tag: "inc", values: [3] })] }))).toEqual([
      "Title: choose how the tag must match",
    ]);
  });

  it("never names a field by its id", () => {
    const c = cond({ all: [leaf("rfiTypeId", "in", { values: [] }), leaf(INC_FIELD, "contains", { values: ["x"] })] });
    const out = messages(c);
    expect(out).toEqual(["Unnamed field: choose at least one value", "Increment: choose what to check"]);
    out.forEach((m) => expect(m).not.toMatch(UUID_RE));
  });
});

describe("leafText", () => {
  it("describes leaves by name", () => {
    expect(leafText(leaf("status", "in", { values: ["open", "openRev1"] }), SCHEMA)).toBe(
      "Status is any of Open, Open (Rev. 1)"
    );
    expect(leafText(leaf("assignedTo", "in", { values: [{ person: PERSON }, { ref: "connection" }] }), SCHEMA)).toBe(
      "Assigned to is any of Pat Lee, The connected ACC account"
    );
    expect(leafText(leaf("dueDate", "within_next_days", { value: 7 }), SCHEMA)).toBe(
      "Due date is within the next 7 days"
    );
    expect(leafText(leaf("dueDate", "before", { value: "2026-12-01" }), SCHEMA)).toBe("Due date is before 12/01/2026");
    expect(leafText(leaf("dueDate", "overdue"), SCHEMA)).toBe("Due date is overdue");
    expect(leafText(leaf("daysOpen", "more_than", { value: 30 }), SCHEMA)).toBe("Days open more than 30 days");
    expect(leafText(leaf("title", "contains", { values: ["roof", "slab"] }), SCHEMA)).toBe(
      "Title contains any of “roof”, “slab”"
    );
    expect(leafText(leaf(INC_FIELD, "is_empty"), SCHEMA)).toBe("Increment is empty");
  });

  it("describes tag leaves per match mode", () => {
    const tag = (match, values) => leaf("title", "has_tag", { tag: "inc", match, values });
    expect(leafText(tag("clean", [3, 4]), SCHEMA)).toBe("Title has tag INC 3, 4");
    expect(leafText(tag("any", [3]), SCHEMA)).toBe("Title has tag INC 3, incl. misspellings");
    expect(leafText(tag("other", [3]), SCHEMA)).toBe("Title has a different INC tag");
    expect(leafText(tag("none"), SCHEMA)).toBe("Title has no INC tag");
  });

  it("uses the author's label when it is a name", () => {
    expect(leafText(leaf("title", "has_tag", { tag: "inc", match: "clean", values: [3], label: "Title tag INC 3" }), SCHEMA)).toBe(
      "Title tag INC 3"
    );
    expect(leafText(leaf("status", "in", { values: ["open"], label: OPT3 }), SCHEMA)).toBe("Status is any of Open");
  });

  it("never shows ids: unnamed fields/options and unknown values get neutral copy", () => {
    const texts = [
      leafText(leaf(INC_FIELD, "in", { values: [OPT3, OPT_UNNAMED, OPT_GONE] }), SCHEMA),
      leafText(leaf(INC_FIELD, "in", { values: [OPT_GONE, "75373abc-6666-4222-8333-944455556666"] }), SCHEMA),
      leafText(leaf(HIDDEN_FIELD, "in", { values: [OPT3] }), SCHEMA),
      leafText(leaf("rfiTypeId", "has_value"), SCHEMA),
      leafText(leaf("assignedTo", "in", { values: [{ person: "a1b2c3d4-0000-4000-8000-000000000000" }] }), SCHEMA),
      leafText(leaf("title", "has_tag", { tag: "f00dcafe-0000-4000-8000-000000000000", match: "none" }), SCHEMA),
      leafText(leaf("status", "in", { values: ["weird"] }), SCHEMA),
    ];
    expect(texts).toEqual([
      "Increment is any of INC 3, Unnamed option, 1 value is no longer known",
      "Increment is any of 2 values are no longer known",
      "Unnamed field is any of 1 value is no longer known",
      "Unnamed field has any value",
      "Assigned to is any of 1 value is no longer known",
      "Title checks a tag set that no longer exists",
      "Status is any of 1 value is no longer known",
    ]);
    texts.forEach((t) => expect(t).not.toMatch(UUID_RE));
  });
});
