// @vitest-environment jsdom
// Edit views: no Columns card (a line links to Table columns, through the same discard check as
// Cancel), the saved search under Advanced, plain words for the rule and the narrowing.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import ViewsConfig from "../ViewsConfig.jsx";

afterEach(cleanup);

const col = (key, label, order) => ({ key, label, enabled: true, order, type: "string" });
const cond = (...all) => ({ v: 1, kind: "rfi", root: { all } });
const leaf = { field: "title", op: "contains", values: ["INC 3"] };
const VIEW = {
  id: "v1", name: "My review", visibility: "private", version: 4, canEdit: true, canEditBase: false,
  query: "", columns: [col("status", "Status", 1), col("title", "Title", 2)],
  filter: cond(), baseFilter: null,
};
const INC = {
  ...VIEW, id: "v2", name: "INC 3", visibility: "shared", position: 0, canEditBase: true, hasReview: true,
  query: "embed", baseFilter: { include: cond(leaf), review: cond(leaf) },
};

function renderViews({ views = [VIEW], initialViewId = "v1", onOpenColumns = vi.fn() } = {}) {
  const api = { get: vi.fn(async () => ({ fields: [], statusGroups: [], tagSets: [], people: [] })), put: vi.fn() };
  render(
    <ViewsConfig
      api={api}
      initialListing={{ views }}
      initialViewId={initialViewId}
      onCancel={vi.fn()}
      onSaved={vi.fn()}
      onOpenColumns={onOpenColumns}
    />
  );
  return { onOpenColumns, api };
}

describe("ViewsConfig page", () => {
  it("has no Columns card: a line links to Table columns for the view being edited", async () => {
    const confirm = vi.spyOn(window, "confirm");
    const { onOpenColumns } = renderViews();
    await act(() => Promise.resolve());
    expect(screen.queryByRole("switch", { name: "Show Status" })).toBeNull();
    expect(screen.queryByText(/^Columns \(/)).toBeNull();
    expect(screen.getByText("Columns are set in Table columns.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open Table columns" }));
    expect(confirm).not.toHaveBeenCalled();
    expect(onOpenColumns).toHaveBeenCalledWith("v1");
    confirm.mockRestore();
  });

  it("asks before dropping unsaved changes, and stays when the user says no", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const { onOpenColumns } = renderViews();
    await act(() => Promise.resolve());
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Renamed" } });
    fireEvent.click(screen.getByRole("button", { name: "Open Table columns" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringMatching(/unsaved changes/));
    expect(onOpenColumns).not.toHaveBeenCalled();
    confirm.mockReturnValue(true);
    fireEvent.click(screen.getByRole("button", { name: "Open Table columns" }));
    expect(onOpenColumns).toHaveBeenCalledWith("v1");
    confirm.mockRestore();
  });

  it("the header's How views work opens the help panel", async () => {
    renderViews();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "How views work" }));
    expect(await screen.findByRole("dialog", { name: "How views work" })).toBeTruthy();
  });

  it("without onOpenColumns the line stays, without a link", async () => {
    renderViews({ onOpenColumns: null });
    await act(() => Promise.resolve());
    expect(screen.getByText("Columns are set in Table columns.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open Table columns" })).toBeNull();
  });

  it("keeps the saved search under Advanced, closed while empty", async () => {
    renderViews();
    await act(() => Promise.resolve());
    const advanced = screen.getByRole("button", { name: "Advanced" });
    expect(advanced.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByLabelText("Saved search")).toBeNull();
    fireEvent.click(advanced);
    expect(screen.getByLabelText("Saved search")).toBeTruthy();
  });

  it("opens Advanced when the view has a saved search, and uses the new words", async () => {
    renderViews({ views: [INC], initialViewId: "v2" });
    await act(() => Promise.resolve());
    expect(screen.getByRole("button", { name: "Advanced" }).getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByLabelText("Saved search").value).toBe("embed");
    expect(screen.getByText("Narrow this view")).toBeTruthy();
    expect(screen.getByText("The rule")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "List RFIs when" })).toBeTruthy();
    expect(screen.getByLabelText("Send to Needs review when…")).toBeTruthy();
    const text = document.body.textContent;
    for (const old of ["Base filter", "Use a review pile", "Send to review", "Has a review pile", "Include"]) {
      expect(text).not.toContain(old);
    }
  });
});

describe("ViewsConfig Advanced: groups", () => {
  it("starts from each view's rule: a switch turned on in one view is off in the next", async () => {
    const other = { ...VIEW, id: "v4", name: "Other list", version: 1 };
    renderViews({ views: [VIEW, other] });
    await act(() => Promise.resolve());
    const sw = () => screen.getByRole("switch", { name: "Advanced: groups" });
    expect(sw().getAttribute("aria-checked")).toBe("false");
    fireEvent.click(sw());
    expect(sw().getAttribute("aria-checked")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: /Other list/ }));
    expect(screen.getByLabelText("Name").value).toBe("Other list");
    expect(sw().getAttribute("aria-checked")).toBe("false");
  });
});

describe("ViewsConfig label views", () => {
  const PRESET = { preset: "label", v: 1, tagSet: "inc", value: 3, where: ["field", "type", "title"] };
  const SENTENCE = "RFIs labelled INC 3 in Increment (the label field), the type or the title.";
  const LABEL = {
    ...VIEW, id: "v3", name: "INC 3", visibility: "shared", position: 0, canEditBase: true,
    baseFilter: PRESET, rulePreset: PRESET, baseSummary: SENTENCE,
  };

  function renderLabel(view = LABEL, extraSchema = {}) {
    const schema = { fields: [], statusGroups: [], tagSets: [{ id: "inc", name: "INC", from: 1, to: 6 }], people: [], ...extraSchema };
    const api = {
      get: vi.fn(async () => schema),
      post: vi.fn(async () => ({ examples: [], counts: {} })), // Try it beside an open editor
      put: vi.fn(async (_p, body) => ({ ...view, ...body, version: view.version + 1 })),
    };
    render(<ViewsConfig api={api} initialListing={{ views: [view] }} initialViewId={view.id} onCancel={vi.fn()} onSaved={vi.fn()} />);
    return api;
  }

  it("a stored label outside the tag set's range shows by name in the form, not blank", async () => {
    const outside = { ...PRESET, value: 8 };
    renderLabel({ ...LABEL, baseFilter: outside, rulePreset: outside, baseSummary: "RFIs labelled INC 8." });
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByRole("combobox", { name: "Label" }).textContent).toBe("INC 8 (not in the label set)");
  });

  it("shows the sentence and no form until Change; the list says Label view", async () => {
    renderLabel();
    await act(() => Promise.resolve());
    expect(screen.getByText("What this view lists")).toBeTruthy();
    expect(screen.getByTestId("rule-sentence").textContent).toBe(SENTENCE);
    expect(screen.getByText(/Label view/)).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Label" })).toBeNull();
    expect(screen.queryByText("List RFIs when")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByRole("combobox", { name: "Label" })).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "The label field" })).toBeTruthy();
  });

  it("the form saves a preset body", async () => {
    const api = renderLabel();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "The type" }));
    expect(screen.getByTestId("rule-sentence").textContent).toMatch(/^RFIs labelled INC 3 in the label field or the title\./);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save view" }));
    });
    expect(api.put).toHaveBeenCalledWith(
      "/views/v3",
      { version: 4, baseFilter: { ...PRESET, where: ["field", "title"] } },
      expect.anything()
    );
  });

  it("a stored preset turns custom from the server's expansion (ruleConditions) after a confirm", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const raw = { include: cond(leaf), review: cond(leaf) };
    const api = renderLabel({ ...LABEL, ruleConditions: raw });
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    const button = screen.getByRole("button", { name: "Edit as custom conditions" });
    expect(button.disabled).toBe(false);
    expect(screen.queryByText(/can't start from this rule yet/)).toBeNull();
    fireEvent.click(button);
    expect(confirm).toHaveBeenCalled();
    expect(screen.getByText("List RFIs when")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Save view" }));
    });
    expect(api.put).toHaveBeenCalledWith("/views/v3", { version: 4, baseFilter: raw }, expect.anything());
    confirm.mockRestore();
  });

  it("the label field tick is greyed with the reason when the project has none", async () => {
    const where = { ...PRESET, where: ["type", "title"] };
    renderLabel({ ...LABEL, baseFilter: where, rulePreset: where }, { hasLabelField: false });
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByRole("checkbox", { name: "The label field" }).disabled).toBe(true);
    expect(screen.getByText("This project has no label field")).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: "The type" }).disabled).toBe(false);
  });

  it("a stored preset the server could not expand can't turn custom, with the reason", async () => {
    renderLabel();
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    expect(screen.getByRole("button", { name: "Edit as custom conditions" }).disabled).toBe(true);
    expect(screen.getByText(/can't start from this rule yet/)).toBeTruthy();
  });

  it("a recognised setup-built rule turns custom after a confirm", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderLabel({ ...LABEL, baseFilter: { include: cond(leaf), review: null } });
    await act(() => Promise.resolve());
    fireEvent.click(screen.getByRole("button", { name: "Change" }));
    fireEvent.click(screen.getByRole("button", { name: "Edit as custom conditions" }));
    expect(confirm).toHaveBeenCalled();
    expect(screen.getByText("List RFIs when")).toBeTruthy();
    confirm.mockRestore();
  });

  it("a Staff member (no canEditBase) sees the sentence only", async () => {
    renderLabel({ ...LABEL, canEditBase: false });
    await act(() => Promise.resolve());
    expect(screen.getByTestId("rule-sentence").textContent).toBe(SENTENCE);
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
  });
});
