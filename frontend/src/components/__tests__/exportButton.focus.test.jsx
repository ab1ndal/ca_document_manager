// @vitest-environment jsdom
// The Export disclosure: Tab-reachable buttons, Escape closes and returns focus to Export.
import React from "react";
import { describe, it, expect, afterEach } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ExportButton from "../ExportButton.jsx";

afterEach(cleanup);

describe("ExportButton disclosure", () => {
  it("opens a plain list and Escape returns focus to Export", () => {
    render(<ExportButton data={{ items: [{ id: "a" }] }} fields={[]} lookups={{}} meta={{ view: "INC 3" }} />);
    const trigger = screen.getByRole("button", { name: /export/i });
    fireEvent.click(trigger);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    const list = document.getElementById(trigger.getAttribute("aria-controls"));
    expect(list).not.toBeNull();
    expect(list.querySelector("[role]")).toBeNull();

    const item = screen.getByRole("button", { name: /export excel/i });
    item.focus();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(trigger);
  });
});
