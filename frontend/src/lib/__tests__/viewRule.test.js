import { describe, it, expect } from "vitest";
import {
  ruleSentence, labelOptions, labelChoices, OUTSIDE_LABEL_SET, togglePlace, labelPlaces, presetProblem, WHERE_REQUIRED, customStart, draftToCustom,
  draftFromView, draftChanges, putBody, saveBlockers, placeOffReason, NO_LABEL_FIELD,
  customStartFor, EDIT_AS_CUSTOM_SAVE_FIRST, EDIT_AS_CUSTOM_OFF,
} from "../viewsConfig.js";

describe("Edit as custom conditions + label field", () => {
  const P = { preset: "label", v: 1, tagSet: "inc", value: 3, where: ["field", "type", "title"] };
  const c = (...all) => ({ v: 1, kind: "rfi", root: { all } });
  const l = { field: "title", op: "contains", values: ["INC 3"] };

  it("a stored preset starts from ruleConditions and always sends them", () => {
    const raw = { include: c(l), review: c(l) };
    const view = { id: "v", name: "INC 3", visibility: "shared", version: 2, filter: c(), columns: [],
      baseFilter: P, rulePreset: P, ruleConditions: raw };
    expect(customStart(view)).toEqual(raw);
    expect(customStart({ ...view, ruleConditions: null })).toBeNull();
    const custom = draftToCustom(draftFromView(view), customStart(view));
    expect(draftChanges(custom, view, { canEditBase: true })).toEqual({ baseFilter: raw });
  });

  it("an edited label never converts the saved rule's conditions (save it first)", () => {
    const raw = { include: c(l), review: c(l) };
    const stored = { ...P, fieldKey: "k1" };
    const view = { id: "v", name: "INC 3", visibility: "shared", version: 2, filter: c(), columns: [],
      baseFilter: stored, rulePreset: stored, ruleConditions: raw };
    expect(customStartFor(view, stored)).toEqual({ start: raw, off: "" });
    expect(customStartFor(view, { ...stored })).toEqual({ start: raw, off: "" });
    for (const edited of [{ ...stored, value: 4 }, togglePlace(stored, "type", false)]) {
      expect(customStartFor(view, edited)).toEqual({ start: null, off: EDIT_AS_CUSTOM_SAVE_FIRST });
    }
    expect(customStartFor({ ...view, ruleConditions: null }, stored))
      .toEqual({ start: null, off: EDIT_AS_CUSTOM_OFF });
  });

  it("the label field is off only when the project has none, and only for ticking on", () => {
    expect(placeOffReason("field", { hasLabelField: false })).toBe(NO_LABEL_FIELD);
    expect(placeOffReason("field", { hasLabelField: false }, true)).toBe("");
    expect(placeOffReason("field", { hasLabelField: true })).toBe("");
    expect(placeOffReason("field", null)).toBe("");
    expect(placeOffReason("type", { hasLabelField: false })).toBe("");
  });
});

const leaf = { field: "title", op: "contains", values: ["x"] };
const cond = (...children) => ({ v: 1, kind: "rfi", root: { all: children } });
const schema = { tagSets: [{ id: "inc", name: "INC", from: 1, to: 6 }, { id: "pkg", name: "Package", from: 1, to: 4 }] };
const RFI = { countOne: "RFI", countMany: "RFIs" };
const SUB = { countOne: "submittal", countMany: "submittals" };
const preset = (where, extra = {}) => ({ preset: "label", v: 1, tagSet: "inc", value: 3, where, ...extra });

describe("ruleSentence", () => {
  it("prefers the server's baseSummary", () => {
    expect(ruleSentence({ baseSummary: "From the server.", rulePreset: preset(["title"]) }, RFI)).toBe("From the server.");
  });

  it("INC 3 with the label field, type and title", () => {
    expect(ruleSentence({ rulePreset: preset(["field", "type", "title"]) }, RFI, schema)).toBe(
      "RFIs labelled INC 3 in the label field, the type or the title. RFIs where these disagree, or that mention INC 3 only in the question, go to Needs review."
    );
  });

  it("INC 3 without the field", () => {
    expect(ruleSentence({ rulePreset: preset(["type", "title"]) }, RFI, schema)).toMatch(/^RFIs labelled INC 3 in the type or the title\. /);
  });

  it("a submittal label view (title only)", () => {
    expect(ruleSentence({ rulePreset: preset(["title"], { tagSet: "pkg", value: 2 }) }, SUB, schema)).toBe(
      "submittals labelled Package 2 in the title. submittals that mention Package 2 only in the question go to Needs review."
    );
  });

  it("All: every item NYA took part in", () => {
    expect(ruleSentence({ baseFilter: null, rulePreset: null, baseSummary: null }, RFI)).toBe("Every RFI NYA took part in.");
    expect(ruleSentence({ baseFilter: null }, SUB)).toBe("Every submittal NYA took part in.");
  });

  it("custom: the server's summary", () => {
    expect(ruleSentence({ baseFilter: { include: cond(leaf) }, rulePreset: null, baseSummary: "Included: Title contains x" }, RFI))
      .toBe("Included: Title contains x");
  });

  it("filter only: every item, also only the narrowing", () => {
    expect(ruleSentence({ baseFilter: null, filter: cond(leaf), filterSummary: "Title contains x" }, RFI))
      .toBe("Every RFI NYA took part in. Also only: Title contains x");
    expect(ruleSentence({ baseFilter: null, filter: cond(), filterSummary: "No filter" }, RFI)).toBe("Every RFI NYA took part in.");
  });
});

describe("the label form helpers", () => {
  it("values come from the tag set's range; ticks keep the fixed order", () => {
    expect(labelOptions("inc", schema).map((o) => o.label)).toEqual(["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6"]);
    expect(labelOptions("missing", schema)).toEqual([]);
    expect(togglePlace(preset(["title"]), "field", true).where).toEqual(["field", "title"]);
    expect(togglePlace(preset(["field", "type", "title"]), "type", false).where).toEqual(["field", "title"]);
    expect(labelPlaces("submittal").map((p) => p.id)).toEqual(["title"]);
    expect(presetProblem(preset([]))).toBe(WHERE_REQUIRED);
    expect(presetProblem(preset(["title"]))).toBe("");
  });

  it("a stored label outside the tag set's range is offered by name, never blank", () => {
    const labels = (v) => labelChoices("inc", v, schema).map((o) => o.label);
    expect(labels(3)).toEqual(["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6"]);
    expect(labels(8)).toEqual(["INC 1", "INC 2", "INC 3", "INC 4", "INC 5", "INC 6", `INC 8 (${OUTSIDE_LABEL_SET})`]);
    expect(labelChoices("inc", 8, schema).at(-1)).toMatchObject({ value: 8, outside: true });
    expect(labels(null)).toHaveLength(6);
    expect(labelChoices("missing", 2, schema).map((o) => o.label)).toEqual([`MISSING 2 (${OUTSIDE_LABEL_SET})`]);
  });

  it("a label view's draft sends only the preset body when the form changed it", () => {
    const view = { id: "v", name: "INC 3", visibility: "shared", version: 2, filter: cond(), columns: [],
      baseFilter: preset(["field", "type", "title"]), rulePreset: preset(["field", "type", "title"]) };
    const draft = draftFromView(view);
    expect(draft.custom).toBe(false);
    expect(draftChanges(draft, view, { canEditBase: true })).toEqual({});
    const next = { ...draft, preset: { ...draft.preset, value: 4 } };
    expect(putBody(next, view, { canEditBase: true })).toEqual({ version: 2, baseFilter: preset(["field", "type", "title"], { value: 4 }) });
    expect(saveBlockers({ ...draft, preset: preset([]) }, view, null, { canEditBase: true })).toEqual([`The rule: ${WHERE_REQUIRED}`]);
    expect(customStart(view)).toBeNull();
  });

  it("a recognised setup-built rule turns custom from its stored conditions", () => {
    const view = { id: "v", name: "INC 3", visibility: "shared", version: 2, filter: cond(), columns: [],
      baseFilter: { include: cond(leaf), review: null }, rulePreset: preset(["type", "title"]) };
    const start = customStart(view);
    expect(start).toEqual({ include: cond(leaf), review: null });
    const custom = draftToCustom(draftFromView(view), start);
    expect(custom.custom).toBe(true);
    expect(draftChanges(custom, view, { canEditBase: true })).toEqual({});
    const edited = { ...custom, include: cond(leaf, leaf) };
    expect(draftChanges(edited, view, { canEditBase: true }).baseFilter).toEqual({ include: cond(leaf, leaf), review: null });
  });
});
