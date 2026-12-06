// @vitest-environment jsdom
// Received vs answered chart: below `sm` only the last 13 points are drawn, with a way to the
// table, which still lists every point; end labels wear text ink, not the series colour.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import SeriesLines from "../dashboard/SeriesLines.jsx";

const POINTS = Array.from({ length: 27 }, (_, i) => {
  const d = new Date(Date.UTC(2026, 5, 1 + i * 7));
  return { start: d.toISOString().slice(0, 10), received: i % 5, answered: i % 3, medianDays: 2, responses: 1, partial: i === 26 };
});

function mockWidth(wide) {
  window.matchMedia = vi.fn(() => ({ matches: wide, addEventListener: () => {}, removeEventListener: () => {} }));
}

afterEach(() => {
  cleanup();
  delete window.matchMedia;
});

describe("SeriesLines", () => {
  it("narrow screens draw the last 13 points and link to the full table", () => {
    mockWidth(false);
    render(<SeriesLines series={{ unit: "week", points: POINTS }} weeks={26} />);
    expect(screen.getByText(/Last 13 weeks shown \(wider screen for more\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "all in the table" }));
    expect(document.querySelectorAll("tbody tr").length).toBe(27);
  });

  it("wide screens draw every point without the note", () => {
    mockWidth(true);
    render(<SeriesLines series={{ unit: "week", points: POINTS }} weeks={26} />);
    expect(screen.queryByText(/wider screen for more/)).toBeNull();
    const labels = [...document.querySelectorAll("svg text")].filter((t) => ["Received", "Answered"].includes(t.textContent));
    expect(labels.length).toBe(2);
    labels.forEach((t) => expect(t.getAttribute("fill")).toBe("#334155"));
  });
});
