// @vitest-environment jsdom
// StaffPicker: the NYA list search (debounced GET /people/candidates), grouped "NYA staff" /
// "New in the NYA list (not reviewed yet)", and the combobox keyboard contract (APG).
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import StaffPicker from "../StaffPicker.jsx";
import ComboList from "@/components/ui/ComboList";
import { ApiError } from "@/lib/api";

afterEach(cleanup);

const CANDIDATES = {
  kept: [
    { firmPersonId: "f1", name: "Eleanor Siow", initials: "ES", email: "es@nya.com", jobTitle: "Engineer", onProject: null },
    { firmPersonId: "f2", name: "Ana Zhou", initials: "AZ", email: "az@nya.com", jobTitle: null, onProject: "inactive" },
  ],
  new: [{ firmPersonId: "f3", name: "Nina New", initials: "NN", email: "nn@nya.com", jobTitle: "Intern", onProject: null }],
  truncated: false,
};

const flush = () => act(async () => {
  vi.advanceTimersByTime(250);
  for (let i = 0; i < 5; i++) await Promise.resolve();
});

describe("StaffPicker", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("groups reviewed staff and new people, says how many, offers Make active again", async () => {
    const api = { get: vi.fn(async () => CANDIDATES) };
    render(<StaffPicker api={api} onPick={() => {}} />);
    await flush();
    expect(api.get).toHaveBeenCalledWith("/people/candidates?q=", expect.anything());
    expect(screen.getByText("2 NYA staff, 1 new in the NYA list.")).toBeTruthy();
    const box = screen.getByRole("combobox", { name: "Search the NYA list" });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    const list = screen.getByRole("listbox");
    const groups = within(list).getAllByRole("group");
    expect(groups.map((g) => g.getAttribute("aria-labelledby") && document.getElementById(g.getAttribute("aria-labelledby")).textContent)).toEqual([
      "NYA staff",
      "New in the NYA list (not reviewed yet)",
    ]);
    expect(within(groups[0]).getAllByRole("option")).toHaveLength(2);
    expect(within(groups[0]).getAllByRole("option")[1].textContent).toContain("Make active again");
    expect(within(groups[1]).getByRole("option").textContent).toContain("An Admin confirms new people.");
  });

  it("searches as you type (debounced) and says when nobody matches", async () => {
    const api = { get: vi.fn(async (path) => (path.endsWith("q=zz") ? { kept: [], new: [], truncated: false } : CANDIDATES)) };
    render(<StaffPicker api={api} onPick={() => {}} />);
    await flush();
    const box = screen.getByRole("combobox");
    fireEvent.change(box, { target: { value: "z" } });
    fireEvent.change(box, { target: { value: "zz" } });
    await flush();
    expect(api.get).toHaveBeenCalledTimes(2); // "" then "zz": "z" never sent
    expect(screen.getByRole("listbox").textContent).toContain('Nobody in the NYA list matches "zz".');
  });

  it("a failed search says so with Try again", async () => {
    let fail = true;
    const api = { get: vi.fn(async () => { if (fail) throw new ApiError(500, null); return CANDIDATES; }) };
    render(<StaffPicker api={api} onPick={() => {}} />);
    await flush();
    expect(screen.getByRole("alert").textContent).toContain("Try again");
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await flush();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("meets the combobox contract: expanded, controls, active descendant, Enter picks, Escape keeps the text", async () => {
    const onPick = vi.fn();
    const api = { get: vi.fn(async () => CANDIDATES) };
    render(<StaffPicker api={api} onPick={onPick} />);
    await flush();
    const box = screen.getByRole("combobox");
    expect(box.getAttribute("aria-expanded")).toBe("false");
    expect(document.getElementById(box.getAttribute("aria-controls")).getAttribute("role")).toBe("listbox");
    fireEvent.change(box, { target: { value: "an" } });
    await flush();
    expect(box.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    const active = document.getElementById(box.getAttribute("aria-activedescendant"));
    expect(active.textContent).toContain("Ana Zhou");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(box.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(box);
    expect(box.value).toBe("an"); // Escape closed the list and kept the text
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ firmPersonId: "f2" }));
    expect(box.getAttribute("aria-expanded")).toBe("false");
  });
});

describe("ComboList", () => {
  it("aria-selected follows team membership, not the highlight", () => {
    const items = [{ key: "a", name: "Ana" }, { key: "b", name: "Bo" }];
    render(
      <ComboList label="Team" items={items} query="" onQueryChange={() => {}} onPick={() => {}} multiple isChosen={(i) => i.key === "b"} renderOption={(i) => i.name} />
    );
    const box = screen.getByRole("combobox");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    const [a, b] = screen.getAllByRole("option");
    expect(box.getAttribute("aria-activedescendant")).toBe(a.id); // highlighted
    expect(a.getAttribute("aria-selected")).toBe("false");
    expect(b.getAttribute("aria-selected")).toBe("true");
    expect(screen.getByRole("listbox").getAttribute("aria-multiselectable")).toBe("true");
  });
});
