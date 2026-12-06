// @vitest-environment jsdom
// The holder's countdown under the open editor: only while pausing (10-30 s idle), one place for
// every editor type, never in the way of clicks, and silent (the table's status line speaks).
import React from "react";
import { describe, it, expect, afterEach } from "vitest";
import { cleanup, render } from "@testing-library/react";
import IdleCountdown from "../IdleCountdown.jsx";

afterEach(() => {
  cleanup();
  document.body.innerHTML = "";
});

function editor(cls) {
  const el = document.createElement("div");
  el.className = cls;
  el.getBoundingClientRect = () => ({ top: 100, bottom: 130, left: 40, right: 240, width: 200, height: 30 });
  document.body.appendChild(el);
  return el;
}

const shown = () => document.body.querySelector("[data-idle-countdown]");

describe("IdleCountdown", () => {
  it("shows nothing while typing", () => {
    editor("ag-cell-inline-editing");
    render(<IdleCountdown editing={{ phase: "active", secondsLeft: null }} />);
    expect(shown()).toBeNull();
  });

  it("from 10 s idle: 'Saving in 20 s' under the inline editor, counting down", () => {
    editor("ag-cell-inline-editing");
    const { rerender } = render(<IdleCountdown editing={{ phase: "warning", secondsLeft: 20 }} />);
    expect(shown().textContent).toBe("Saving in 20 s. Press any key to keep editing.");
    expect(shown().style.top).toBe("134px");
    expect(shown().style.left).toBe("40px");
    expect(shown().className).toContain("pointer-events-none");
    expect(shown().getAttribute("aria-hidden")).toBe("true");
    rerender(<IdleCountdown editing={{ phase: "warning", secondsLeft: 7 }} />);
    expect(shown().textContent).toBe("Saving in 7 s. Press any key to keep editing.");
  });

  it("the same place for a popup editor (Notes)", () => {
    const el = editor("ag-popup-editor");
    el.getBoundingClientRect = () => ({ top: 50, bottom: 300, left: 10, right: 400, width: 390, height: 250 });
    render(<IdleCountdown editing={{ phase: "warning", secondsLeft: 15 }} />);
    expect(shown().style.top).toBe("304px");
  });

  it("an explicit anchor wins (detail panel field)", () => {
    editor("ag-cell-inline-editing");
    const el = editor("my-field");
    el.getBoundingClientRect = () => ({ top: 400, bottom: 420, left: 5, right: 100, width: 95, height: 20 });
    render(<IdleCountdown editing={{ phase: "warning", secondsLeft: 12 }} anchor={() => el} />);
    expect(shown().textContent).toContain("Saving in 12 s");
    expect(shown().style.top).toBe("424px");
  });
});
