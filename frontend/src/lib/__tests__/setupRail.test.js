import { describe, it, expect } from "vitest";
import { groupSections, pageSections, sectionStatuses } from "../setupRail.js";

describe("setupRail: groups and section statuses", () => {
  it("groups the shown sections under headings, empty groups left out", () => {
    const g = groupSections(pageSections(["details", "acc", "fields", "log-formats", "delete-project"]));
    expect(g.map((x) => [x.label, x.sections.map((s) => s.id)])).toEqual([
      ["Connect", ["details", "acc"]],
      ["Data", ["fields", "log-formats"]],
      ["Project", ["delete-project"]],
    ]);
    expect(groupSections([{ id: "x", label: "X" }])).toEqual([{ id: "other", label: "More", sections: [{ id: "x", label: "X" }] }]);
    expect(groupSections(undefined)).toEqual([]);
  });

  it("derives a status per section from the checklist steps", () => {
    const st = (target, state, optional = false) => ({ target, state, optional });
    expect(
      sectionStatuses([
        st("connection", "done"),
        st("acc-project", "done"),
        st("document-types", "done"),
        st("document-types", "todo"),
        st("people", "unknown"),
        st("views", "checking"),
        st("fields", "todo", true),
      ])
    ).toEqual({ acc: "done", "document-types": "todo", people: "attention" });
    expect(sectionStatuses(null)).toEqual({});
  });
});
