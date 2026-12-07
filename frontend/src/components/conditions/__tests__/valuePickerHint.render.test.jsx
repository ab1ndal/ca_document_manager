// @vitest-environment jsdom
// The status picker says "Not listed in views" under Draft and Void (ignored RFIs).
import React from "react";
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ValuePicker from "../ValuePicker.jsx";
import { IGNORED_STATUS_HINT, valueChoices } from "@/lib/conditions";

afterEach(cleanup);

const SCHEMA = {
  fields: [{ key: "status", name: "Status", valueKind: "status", operators: ["in"] }],
  statusGroups: [
    { name: "Open", statuses: [{ id: "open", name: "Open" }] },
    { name: "Void", statuses: [{ id: "void", name: "Void", ignored: true }] },
    { name: "Draft", statuses: [{ id: "draft", name: "Draft", ignored: true }] },
  ],
};

describe("status hint", () => {
  it("marks only the ignored statuses", () => {
    const choices = valueChoices({ field: "status", op: "in", values: [] }, SCHEMA);
    expect(choices.map((c) => [c.value, c.hint ?? null])).toEqual([
      ["open", null], ["void", IGNORED_STATUS_HINT], ["draft", IGNORED_STATUS_HINT],
    ]);
  });

  it("shows the hint inside the option, so screen readers read it with the name", () => {
    const choices = valueChoices({ field: "status", op: "in", values: [] }, SCHEMA);
    render(<ValuePicker label="Values" choices={choices} onPick={() => {}} multiple />);
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" });
    const options = screen.getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["Open", "VoidNot listed in views", "DraftNot listed in views"]);
  });
});
