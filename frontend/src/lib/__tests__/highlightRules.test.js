import { describe, it, expect } from "vitest";
import { ApiError, ConflictError, ForbiddenError, NotFoundError } from "../api.js";
import { UUID_SOURCE } from "../fieldCatalog.js";
import {
  MIGRATED_BY,
  conflictText,
  errorText,
  moveRule,
  ruleRows,
  validateDraft,
} from "../highlightRules.js";

const ATTR = "0b6f6a3e-1c2d-4e5f-8a9b-0c1d2e3f4a5b";
const OPTION = "9a8b7c6d-5e4f-4a3b-2c1d-0e9f8a7b6c5d";

const PALETTE = [
  { id: "red", name: "Red" },
  { id: "orange", name: "Orange" },
  { id: "amber", name: "Amber" },
  { id: "green", name: "Green" },
  { id: "teal", name: "Teal" },
  { id: "blue", name: "Blue" },
  { id: "purple", name: "Purple" },
  { id: "gray", name: "Gray" },
];

const rule = (over = {}) => ({
  id: "hr_4f2a9c",
  name: "Impacting field work",
  color: "orange",
  enabled: true,
  position: 0,
  version: 3,
  condition: {
    v: 1,
    kind: "rfi",
    root: { all: [{ field: "status", op: "in", values: ["open"] }, { field: ATTR, op: "in", values: [OPTION] }] },
  },
  summary: "All of: Status is any of Open; Impact To Ongoing Work is any of Metal Deck",
  warnings: [],
  createdBy: "Jane Doe",
  createdAt: "2026-11-29T18:00:00Z",
  updatedBy: "Jane Doe",
  updatedAt: "2026-11-30T21:10:00Z",
  ...over,
});

const payload = (rules, over = {}) => ({ rules, palette: PALETTE, canEdit: true, ...over });

describe("ruleRows", () => {
  it("gives each rule its name, color name, summary and last change", () => {
    expect(ruleRows(payload([rule()]))).toEqual([
      {
        id: "hr_4f2a9c",
        name: "Impacting field work",
        color: "orange",
        colorName: "Orange",
        enabled: true,
        summary: "All of: Status is any of Open; Impact To Ongoing Work is any of Metal Deck",
        changedText: "Last changed by Jane Doe, 11/30/2026 1:10 PM PT",
        warnings: [],
        canEdit: true,
      },
    ]);
  });

  it("keeps the server's priority order", () => {
    const rows = ruleRows(payload([rule({ id: "b", name: "B" }), rule({ id: "a", name: "A" })]));
    expect(rows.map((r) => r.name)).toEqual(["B", "A"]);
  });

  it("renders an unknown or missing color as Gray", () => {
    const [unknown, missing] = ruleRows(payload([rule({ color: "pink" }), rule({ color: undefined })]));
    expect(unknown).toMatchObject({ color: "gray", colorName: "Gray" });
    expect(missing).toMatchObject({ color: "gray", colorName: "Gray" });
  });

  it("shows the migration author without 'Last changed by'", () => {
    const [row] = ruleRows(payload([rule({ updatedBy: MIGRATED_BY })]));
    expect(MIGRATED_BY).toBe("Set up from the previous highlight settings");
    expect(row.changedText).toBe("Set up from the previous highlight settings, 11/30/2026 1:10 PM PT");
  });

  it("leaves out what the payload lacks", () => {
    const [noDate, noAuthor, neither] = ruleRows(
      payload([rule({ updatedAt: null }), rule({ updatedBy: "" }), rule({ updatedBy: null, updatedAt: null })])
    );
    expect(noDate.changedText).toBe("Last changed by Jane Doe");
    expect(noAuthor.changedText).toBe("Last changed 11/30/2026 1:10 PM PT");
    expect(neither.changedText).toBe("");
  });

  it("words each warning as the inactive-rule note", () => {
    const [row] = ruleRows(payload([rule({ warnings: ["Impact To Ongoing Work is no longer a field"] })]));
    expect(row.warnings).toEqual(["This rule can't be checked right now: Impact To Ongoing Work is no longer a field"]);
  });

  it("is read-only without canEdit, and enabled only when true", () => {
    const [row] = ruleRows(payload([rule({ enabled: false })], { canEdit: false }));
    expect(row).toMatchObject({ canEdit: false, enabled: false });
    expect(ruleRows({ rules: [rule()] })[0].canEdit).toBe(false);
  });

  it("tolerates a missing or malformed payload", () => {
    expect(ruleRows(null)).toEqual([]);
    expect(ruleRows({ rules: "nope" })).toEqual([]);
    expect(ruleRows(payload([null, rule()]))).toHaveLength(1);
  });
});

describe("validateDraft", () => {
  const rules = [rule({ id: "hr_000001", name: "Impacting field work" }), rule({ id: "hr_000002", name: "INC 3 CCD" })];
  const draft = (over = {}) => ({ id: null, name: "Late answers", color: "red", ...over });

  it("accepts a good draft", () => {
    expect(validateDraft(draft(), rules, PALETTE)).toEqual({});
  });

  it("needs a name of 1-60 characters", () => {
    expect(validateDraft(draft({ name: "   " }), rules, PALETTE)).toEqual({ name: "Enter a name." });
    expect(validateDraft(draft({ name: undefined }), rules, PALETTE)).toEqual({ name: "Enter a name." });
    expect(validateDraft(draft({ name: "x".repeat(61) }), rules, PALETTE)).toEqual({ name: "Use at most 60 characters." });
    expect(validateDraft(draft({ name: ` ${"x".repeat(60)} ` }), rules, PALETTE)).toEqual({});
  });

  it("refuses control characters like the server", () => {
    expect(validateDraft(draft({ name: "Late\tanswers" }), rules, PALETTE)).toEqual({
      name: "Remove tabs, line breaks and other hidden characters.",
    });
  });

  it("refuses another rule's name, folded for case and spacing", () => {
    expect(validateDraft(draft({ name: "  inc   3 ccd " }), rules, PALETTE)).toEqual({
      name: 'Another rule is already called "inc   3 ccd"',
    });
  });

  it("allows the rule's own name", () => {
    expect(validateDraft(draft({ id: "hr_000002", name: "INC 3 ccd" }), rules, PALETTE)).toEqual({});
  });

  it("needs one of the palette's colors", () => {
    expect(validateDraft(draft({ color: null }), rules, PALETTE)).toEqual({ color: "Choose a color." });
    expect(validateDraft(draft({ color: "pink" }), rules, PALETTE)).toEqual({ color: "Choose a color." });
    expect(validateDraft(draft({ name: "", color: "" }), rules, PALETTE)).toEqual({
      name: "Enter a name.",
      color: "Choose a color.",
    });
  });
});

describe("conflictText", () => {
  it("names who changed the rule", () => {
    expect(conflictText({ error: "stale_rule", rule: rule({ updatedBy: "Sam Lee" }) })).toBe(
      "Sam Lee changed this rule. Reload it to see their changes."
    );
  });

  it("accepts the api wrapper's ConflictError", () => {
    const err = new ConflictError(null, { error: "stale_rule", rule: rule({ updatedBy: "Sam Lee" }) });
    expect(conflictText(err)).toBe("Sam Lee changed this rule. Reload it to see their changes.");
  });

  it("says someone else when the author is unknown or the rule is gone", () => {
    expect(conflictText({ error: "stale_rule", rule: rule({ updatedBy: "" }) })).toBe(
      "Someone else changed this rule. Reload it to see their changes."
    );
    expect(conflictText({ error: "stale_rule", rule: null })).toBe(
      "Someone else changed this rule. Reload it to see their changes."
    );
  });

  it("reports a reordered list", () => {
    expect(conflictText({ error: "rules_changed", rules: [] })).toBe("The list changed — reloaded.");
  });
});

describe("errorText", () => {
  it("joins invalid_rule messages", () => {
    const err = new ApiError(422, { error: "invalid_rule", messages: ["Add at least one condition", 'Another rule is already called "A"'] });
    expect(errorText(err)).toBe('Add at least one condition. Another rule is already called "A"');
  });

  it("states the rule limit", () => {
    expect(errorText(new ApiError(422, { error: "rule_limit", limit: 30 }))).toBe(
      "A project can have up to 30 highlight rules."
    );
  });

  it("words conflicts like conflictText", () => {
    expect(errorText(new ConflictError(null, { error: "rules_changed", rules: [] }))).toBe("The list changed — reloaded.");
  });

  it("falls back to the setup wording", () => {
    expect(errorText(new ForbiddenError(null))).toBe("You don't have permission to do that.");
    expect(errorText(new NotFoundError(null))).toBe("This project is no longer available.");
    expect(errorText(new ApiError(500, null))).toBe("Something went wrong — please try again.");
  });
});

describe("moveRule", () => {
  const ids = ["a", "b", "c", "d"];

  it("moves one id and leaves the input alone", () => {
    expect(moveRule(ids, 0, 2)).toEqual(["b", "c", "a", "d"]);
    expect(moveRule(ids, 3, 0)).toEqual(["d", "a", "b", "c"]);
    expect(ids).toEqual(["a", "b", "c", "d"]);
  });

  it("clamps the target and ignores a bad source", () => {
    expect(moveRule(ids, 1, 99)).toEqual(["a", "c", "d", "b"]);
    expect(moveRule(ids, 1, -5)).toEqual(["b", "a", "c", "d"]);
    expect(moveRule(ids, 7, 0)).toEqual(ids);
    expect(moveRule(ids, 7, 0)).not.toBe(ids);
  });
});

describe("no ids in any view-model string", () => {
  const ID_RE = new RegExp(`hr_[0-9a-f]{6}|${UUID_SOURCE}`, "i");

  // Every shown string; a row's `id` is only a list key and is skipped.
  const strings = (value, key) => {
    if (key === "id") return [];
    if (typeof value === "string") return [value];
    if (Array.isArray(value)) return value.flatMap((v) => strings(v));
    if (value && typeof value === "object") return Object.entries(value).flatMap(([k, v]) => strings(v, k));
    return [];
  };

  it("never shows a rule, field or option id", () => {
    const rules = [
      rule({ warnings: ["Impact To Ongoing Work is no longer a field"] }),
      rule({ id: "hr_abc123", name: "INC 3 CCD", color: "pink", updatedBy: MIGRATED_BY }),
    ];
    const shown = [
      ...strings(ruleRows(payload(rules))),
      ...strings(validateDraft({ id: "hr_abc123", name: "impacting  FIELD work", color: ATTR }, rules, PALETTE)),
      conflictText({ error: "stale_rule", rule: rules[0] }),
      conflictText({ error: "rules_changed", rules }),
      errorText(new ApiError(422, { error: "rule_limit", limit: 30 })),
      errorText(new ConflictError(null, { error: "stale_rule", rule: rules[1] })),
    ];
    expect(shown.length).toBeGreaterThan(10);
    for (const s of shown) expect(s).not.toMatch(ID_RE);
  });

  it("does not show a name that is a raw id", () => {
    const [row] = ruleRows(payload([rule({ name: ATTR, updatedBy: ATTR })]));
    for (const s of strings(row)) expect(s).not.toMatch(ID_RE);
    expect(row.name).toBe("Unnamed rule");
    expect(row.changedText).toBe("Last changed 11/30/2026 1:10 PM PT");
  });
});
