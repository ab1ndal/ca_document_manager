// Smoke render of the highlights list and editor (static markup only — no DOM test setup):
// a reader without edit_rules gets no controls, every control is labelled, and no rule, field
// or option id reaches the page. Behaviour lives in lib/highlightRules.js and is tested there.
import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import RuleList from "../RuleList.jsx";
import RuleEditor from "../RuleEditor.jsx";
import { draftFor, ruleRows } from "@/lib/highlightRules";

const ID_RE = /hr_[0-9a-f]{6}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i;
const ATTR = "743dfa2d-1111-4222-8333-944455556666";
const OPT = "75373abc-3333-4222-8333-944455556666";

const PALETTE = ["red", "orange", "amber", "green", "teal", "blue", "purple", "gray"].map((id) => ({
  id,
  name: id[0].toUpperCase() + id.slice(1),
}));

const rule = (over = {}) => ({
  id: "hr_4f2a9c",
  name: "Impacting field work",
  color: "orange",
  enabled: true,
  position: 0,
  version: 2,
  condition: { v: 1, kind: "rfi", root: { all: [{ field: ATTR, op: "in", values: [OPT] }] } },
  summary: "Impact To Ongoing Work is any of Metal Deck",
  warnings: [],
  createdBy: "Jane Doe",
  createdAt: "2026-11-29T18:00:00Z",
  updatedBy: "Jane Doe",
  updatedAt: "2026-11-30T21:10:00Z",
  ...over,
});

const SCHEMA = {
  fields: [{ key: ATTR, name: "Impact To Ongoing Work", valueKind: "options", operators: ["in"], options: [{ id: OPT, name: "Metal Deck" }] }],
  statusGroups: [],
  tagSets: [],
  people: [],
};

const noop = () => {};
const list = (canEdit) =>
  renderToStaticMarkup(
    <RuleList
      rows={ruleRows({ rules: [rule(), rule({ id: "hr_00aa11", name: "INC 3 CCD", enabled: false })], palette: PALETTE, canEdit })}
      onMove={noop}
      onToggle={noop}
      onEdit={noop}
      onDuplicate={noop}
      onDelete={noop}
    />
  );

describe("RuleList", () => {
  it("shows a reader names and summaries with nothing to press", () => {
    const html = list(false);
    expect(html).toContain("Impacting field work");
    expect(html).toContain("Impact To Ongoing Work is any of Metal Deck");
    expect(html).toContain("Off");
    expect(html).not.toContain("<button");
    expect(html).not.toMatch(ID_RE);
  });

  it("gives an editor labelled move, switch, edit, duplicate and delete controls", () => {
    const html = list(true);
    for (const label of [
      'Move &quot;Impacting field work&quot; down',
      'Move &quot;INC 3 CCD&quot; up',
      'Use &quot;INC 3 CCD&quot;',
      'Edit &quot;Impacting field work&quot;',
      'Duplicate &quot;Impacting field work&quot;',
      'Delete &quot;INC 3 CCD&quot;',
    ]) {
      expect(html).toContain(`aria-label="${label}"`);
    }
    expect(html).toContain('role="switch"');
    expect(html).not.toMatch(ID_RE);
  });
});

describe("RuleEditor", () => {
  const editor = (schema) =>
    renderToStaticMarkup(
      <RuleEditor
        draft={draftFor(rule())}
        title="Edit rule"
        palette={PALETTE}
        rules={[rule()]}
        schema={schema}
        schemaError=""
        api={{ post: async () => ({}) }}
        tryViewName="INC 3"
        onChange={noop}
        onSave={noop}
        onCancel={noop}
      />
    );

  it("offers the eight colors as a labelled radio group", () => {
    const html = editor(SCHEMA);
    expect(html).toContain('role="radiogroup"');
    for (const p of PALETTE) expect(html).toContain(`aria-label="${p.name}"`);
    expect((html.match(/type="radio"/g) || []).length).toBe(8);
    expect(html).toContain("Try it on &quot;INC 3&quot;");
  });

  it("names fields and options, never their ids", () => {
    const html = editor(SCHEMA);
    expect(html).toContain("Metal Deck");
    // option/field ids may only appear as control values, never as text
    const text = html.replace(/<[^>]*>/g, " ");
    expect(text).not.toMatch(ID_RE);
  });
});
