// @vitest-environment jsdom
// The Table columns panel: opens on the view / increment shown in the table, says who a save
// reaches, Show switches, locked required columns, setup-hidden columns kept, saves only the
// columns, and asks before dropping unsaved changes.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import ColumnsPanel from "../ColumnsPanel.jsx";
import { ApiError } from "@/lib/api";

afterEach(cleanup);

const UUID = "0b5a2c1e-1111-2222-3333-444455556666";
const col = (key, label, extra = {}) => ({ key, label, enabled: true, order: 1, type: "string", ...extra });
const COLUMNS = [col("customIdentifier", "RFI#"), col("title", "Title"), col("status", "Status"), col(UUID, "Discipline")];
const SOURCE = {
  catalog: {
    projectId: "p",
    version: 1,
    fields: [
      { key: "customIdentifier", name: "RFI#", origin: "builtin", category: "core" },
      { key: "title", name: "Title", origin: "builtin", category: "core" },
      { key: "status", name: "Status", origin: "builtin", category: "workflow" },
      { key: "dueDate", name: "Due", origin: "builtin", category: "dates" },
      { key: UUID, name: "Discipline", origin: "custom", hidden: true, category: "customAttributes" },
    ],
  },
};
const VIEW = {
  id: "v1", name: "My review", visibility: "private", version: 4, canEdit: true, canEditBase: false,
  query: "anchor", columns: COLUMNS, filter: { v: 1, kind: "rfi", root: { all: [] } }, baseFilter: null,
};

const flush = () => act(() => Promise.resolve());

function renderView(over = {}) {
  const api = { put: vi.fn(async (_p, body) => ({ ...VIEW, ...body, version: 5 })), get: vi.fn() };
  const props = {
    open: true, conditions: true, api, view: VIEW, fieldSource: SOURCE, fieldsFailed: false,
    onClose: vi.fn(), onSaved: vi.fn(), onChanged: vi.fn(), onToast: vi.fn(), onMore: vi.fn(),
    onOpenSetupFields: vi.fn(), onReloadFields: vi.fn(), ...over,
  };
  render(<ColumnsPanel {...props} />);
  return { api, props };
}

const showSwitch = (name) => screen.getByRole("switch", { name: `Show ${name}` });
const saveButton = () => screen.getByRole("button", { name: "Save columns" });

describe("ColumnsPanel (conditions)", () => {
  it("opens on the current view and says only its owner sees the columns", () => {
    renderView();
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByText("Columns")).toBeTruthy();
    expect(within(dialog).getByText("My review · only you see these columns")).toBeTruthy();
    expect(within(dialog).getByText("Saves for My review · only you")).toBeTruthy();
    expect(within(dialog).queryByRole("combobox")).toBeNull(); // no view picker inside
  });

  it("a shared view reaches everyone on the project", () => {
    renderView({ view: { ...VIEW, name: "INC 3", visibility: "shared" } });
    expect(screen.getByText("INC 3 · everyone on the project sees these columns")).toBeTruthy();
  });

  it("switch on = shown; turning one off marks the panel unsaved", () => {
    renderView();
    const sw = showSwitch("Status");
    expect(sw.getAttribute("aria-checked")).toBe("true");
    expect(saveButton().disabled).toBe(true);
    fireEvent.click(sw);
    expect(showSwitch("Status").getAttribute("aria-checked")).toBe("false");
    expect(screen.getByText("Unsaved changes · Saves for My review · only you")).toBeTruthy();
    expect(saveButton().disabled).toBe(false);
  });

  it("required columns are locked, not toggleable", () => {
    renderView();
    expect(screen.queryByRole("switch", { name: "Show RFI#" })).toBeNull();
    expect(screen.queryByRole("switch", { name: "Show Title" })).toBeNull();
    expect(screen.getAllByText("Always shown")).toHaveLength(2);
  });

  it("lists setup-hidden columns greyed with a link to setup Fields, and keeps them on save", async () => {
    const { api, props } = renderView();
    const hidden = screen.getByRole("list", { name: "Hidden for this project" });
    expect(within(hidden).getByText("Discipline")).toBeTruthy();
    expect(screen.queryByRole("switch", { name: "Show Discipline" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Open Fields" }));
    expect(props.onOpenSetupFields).toHaveBeenCalled();

    // reorder and toggle the other columns around it
    fireEvent.click(screen.getByRole("button", { name: "Move Status up" }));
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    const [path, body] = api.put.mock.calls[0];
    expect(path).toBe("/views/v1");
    expect(body.columns.map((c) => [c.key, c.enabled, c.order])).toEqual([
      ["customIdentifier", true, 1],
      ["status", false, 2],
      ["title", true, 3],
      [UUID, true, 4],
    ]);
    expect(body.columns[3]).toMatchObject({ label: "Discipline" });
  });

  it("saves only the columns, with the version it opened on, then toasts the scope", async () => {
    const { api, props } = renderView();
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    const body = api.put.mock.calls[0][1];
    expect(Object.keys(body).sort()).toEqual(["columns", "version"]);
    expect(body.version).toBe(4);
    expect(body.columns.find((c) => c.key === "status").enabled).toBe(false);
    expect(props.onSaved).toHaveBeenCalledWith(expect.objectContaining({ id: "v1", version: 5 }));
    expect(props.onToast).toHaveBeenCalledWith("Columns saved for My review · only you", "success");
    expect(props.onClose).toHaveBeenCalled();
  });

  it("adds a field from the picker as a shown column", () => {
    renderView();
    fireEvent.click(screen.getByRole("button", { name: /Add column/ }));
    fireEvent.click(screen.getByRole("button", { name: /Date fields/ }));
    fireEvent.click(screen.getByRole("button", { name: "Add Due column" }));
    expect(showSwitch("Due").getAttribute("aria-checked")).toBe("true");
  });

  it("a stale save adopts the newer view and says the edit was not saved", async () => {
    const newer = { ...VIEW, version: 9 };
    const { props } = renderView({
      api: { put: vi.fn(async () => { throw new ApiError(409, { error: "stale_view", view: newer }); }) },
    });
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(props.onChanged).toHaveBeenCalledWith(newer);
    expect(screen.getByText(/Someone else changed this view/)).toBeTruthy();
    expect(props.onClose).not.toHaveBeenCalled();
  });

  it("closing with unsaved changes asks first", () => {
    const { props } = renderView();
    fireEvent.click(showSwitch("Status"));
    fireEvent.click(screen.getByRole("button", { name: "Close columns" }));
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Discard column changes?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(props.onClose).toHaveBeenCalled();
  });

  it("closing without changes just closes", () => {
    const { props } = renderView();
    fireEvent.click(screen.getByRole("button", { name: "Close columns" }));
    expect(props.onClose).toHaveBeenCalled();
    expect(screen.queryByText("Discard column changes?")).toBeNull();
  });
});

describe("ColumnsPanel (legacy increment)", () => {
  const configs = {
    "INC 3": { searchTerm: "embed", fields: [col("customIdentifier", "RFI#"), col("status", "Status")] },
    "INC 4": { searchTerm: "anchor", fields: [col("title", "Title")] },
  };

  function renderInc(over = {}) {
    const api = { get: vi.fn(async () => configs), post: vi.fn(async () => ({})) };
    const props = {
      open: true, conditions: false, api, increment: "INC 3", initialConfigs: configs, fieldSource: SOURCE,
      onClose: vi.fn(), onSaved: vi.fn(), onToast: vi.fn(), onMore: vi.fn(), onReloadFields: vi.fn(), ...over,
    };
    render(<ColumnsPanel {...props} />);
    return { api, props };
  }

  it("opens on the increment in the table, for everyone on the project", async () => {
    renderInc();
    await flush();
    expect(screen.getByText("INC 3 · everyone on the project sees these columns")).toBeTruthy();
    expect(showSwitch("Status")).toBeTruthy();
  });

  it("saves this increment's columns, keeping its search term and the other increments", async () => {
    const { api, props } = renderInc();
    await flush();
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    const [path, body] = api.post.mock.calls[0];
    expect(path).toBe("/config/increments");
    expect(body.configs["INC 3"].searchTerm).toBe("embed");
    expect(body.configs["INC 3"].fields.find((f) => f.key === "status").enabled).toBe(false);
    expect(body.configs["INC 4"].searchTerm).toBe("anchor");
    expect(props.onSaved).toHaveBeenCalledWith(body.configs);
    expect(props.onToast).toHaveBeenCalledWith("Columns saved for INC 3 · everyone on the project", "success");
  });

  it("pauses saving while the saved settings could not be loaded", async () => {
    renderInc({ api: { get: vi.fn(async () => { throw new Error("down"); }), post: vi.fn() } });
    await flush();
    expect(screen.getByText(/saving is paused/)).toBeTruthy();
    expect(showSwitch("Status").disabled).toBe(true);
    expect(saveButton().disabled).toBe(true);
  });

  it("a failed save keeps the edit and says so", async () => {
    renderInc({ api: { get: vi.fn(async () => configs), post: vi.fn(async () => { throw new Error("x"); }) } });
    await flush();
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(screen.getByText("Couldn't save INC 3. Your changes are still here; try again.")).toBeTruthy();
    expect(showSwitch("Status").getAttribute("aria-checked")).toBe("false");
  });
});

const deferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
};

describe("ColumnsPanel closing", () => {
  it("Cancel with unsaved changes asks first", () => {
    const { props } = renderView();
    fireEvent.click(showSwitch("Status"));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Discard column changes?")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(props.onClose).toHaveBeenCalled();
  });

  it("Esc with unsaved changes asks first", () => {
    const { props } = renderView();
    fireEvent.click(showSwitch("Status"));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Discard column changes?")).toBeTruthy();
  });

  it("a click on the overlay with unsaved changes asks first", async () => {
    const { props } = renderView();
    fireEvent.click(showSwitch("Status"));
    // Radix arms its outside-click listener on the next tick
    await act(() => new Promise((r) => setTimeout(r, 0)));
    const dialog = screen.getByRole("dialog");
    const overlay = [...document.querySelectorAll("[data-state='open']")].find(
      (el) => el !== dialog && !el.contains(dialog) && !dialog.contains(el)
    );
    expect(overlay).toBeTruthy();
    fireEvent.pointerDown(overlay);
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.getByText("Discard column changes?")).toBeTruthy();
  });

  it("Cancel without changes just closes", () => {
    const { props } = renderView();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(props.onClose).toHaveBeenCalled();
  });

  it("returns focus to the button that opened it", async () => {
    function Harness() {
      const [open, setOpen] = React.useState(false);
      return (
        <>
          <button type="button" onClick={() => setOpen(true)}>Table columns</button>
          <ColumnsPanel
            open={open}
            conditions
            api={{ put: vi.fn(), get: vi.fn() }}
            view={VIEW}
            fieldSource={SOURCE}
            onClose={() => setOpen(false)}
            onSaved={vi.fn()}
            onChanged={vi.fn()}
            onReloadFields={vi.fn()}
          />
        </>
      );
    }
    render(<Harness />);
    const opener = screen.getByRole("button", { name: "Table columns" });
    opener.focus();
    fireEvent.click(opener);
    expect(screen.getByRole("dialog")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close columns" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    // Radix hands focus back on the next tick
    await act(() => new Promise((r) => setTimeout(r, 0)));
    expect(document.activeElement).toBe(opener);
  });
});

describe("ColumnsPanel while saving", () => {
  it("locks the editor until the save answers, so no edit is lost when it closes", async () => {
    const put = deferred();
    const { props } = renderView({ api: { put: vi.fn(() => put.promise), get: vi.fn() } });
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(showSwitch("Status").disabled).toBe(true);
    expect(screen.getByRole("button", { name: "Move Status up" }).disabled).toBe(true);
    expect(screen.queryByRole("button", { name: /Add column/ })).toBeNull();
    await act(async () => put.resolve({ ...VIEW, version: 5 }));
    expect(props.onClose).toHaveBeenCalled();
  });
});

describe("ColumnsPanel stale save without the newer copy", () => {
  it("reads the views again and adopts the newer copy, so the next save can go through", async () => {
    const newer = { ...VIEW, version: 9 };
    const put = vi.fn(async () => {
      throw new ApiError(409, { error: "stale_view" });
    });
    const get = vi.fn(async () => ({ views: [{ ...VIEW, id: "other" }, newer] }));
    const { props } = renderView({ api: { put, get } });
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(get).toHaveBeenCalledWith("/views?kind=rfi", expect.anything());
    expect(props.onChanged).toHaveBeenCalledWith(newer);
    expect(screen.getByText(/Someone else changed this view/)).toBeTruthy();

    put.mockImplementation(async (_p, body) => ({ ...newer, ...body, version: 10 }));
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(put.mock.calls[1][1].version).toBe(9);
  });

  it("says so when the newer copy can't be read either", async () => {
    const put = vi.fn(async () => {
      throw new ApiError(409, { error: "stale_view" });
    });
    const get = vi.fn(async () => {
      throw new Error("down");
    });
    renderView({ api: { put, get } });
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(screen.getByText(/Couldn't load the newer copy/)).toBeTruthy();
  });
});

describe("ColumnsPanel (legacy) loading", () => {
  const cached = { "INC 3": { searchTerm: "embed", fields: [col("customIdentifier", "RFI#"), col("status", "Status")] } };
  const fresh = {
    "INC 3": { searchTerm: "embed", fields: [col("customIdentifier", "RFI#"), col("status", "Status"), col("dueDate", "Due")] },
    "INC 4": { searchTerm: "anchor", fields: [col("title", "Title")] },
  };

  function renderLegacy(api, over = {}) {
    const props = {
      open: true, conditions: false, api, increment: "INC 3", initialConfigs: cached, fieldSource: SOURCE,
      onClose: vi.fn(), onSaved: vi.fn(), onToast: vi.fn(), onReloadFields: vi.fn(), ...over,
    };
    const utils = render(<ColumnsPanel {...props} />);
    return { props, ...utils };
  }

  it("keeps editing off until the saved columns are loaded, then edits the fresh copy", async () => {
    const get = deferred();
    const api = { get: vi.fn(() => get.promise), post: vi.fn(async () => ({})) };
    renderLegacy(api);
    expect(screen.getByText("Loading the saved columns…")).toBeTruthy();
    expect(showSwitch("Status").disabled).toBe(true);
    expect(screen.queryByRole("button", { name: /Add column/ })).toBeNull();

    await act(async () => get.resolve(fresh));
    expect(screen.queryByText("Loading the saved columns…")).toBeNull();
    expect(within(screen.getByRole("list", { name: "Columns, in table order" })).getByText("Due")).toBeTruthy();
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    const body = api.post.mock.calls[0][1];
    expect(body.configs["INC 3"].fields.map((f) => f.key)).toEqual(["customIdentifier", "status", "dueDate"]);
    expect(body.configs["INC 4"].searchTerm).toBe("anchor");
  });

  it("doesn't read the saved columns while closed, nor again when the increment changes", async () => {
    const api = { get: vi.fn(async () => fresh), post: vi.fn() };
    const { props, rerender } = renderLegacy(api, { open: false });
    await flush();
    expect(api.get).not.toHaveBeenCalled();
    rerender(<ColumnsPanel {...props} increment="INC 4" />);
    await flush();
    expect(api.get).not.toHaveBeenCalled();
    rerender(<ColumnsPanel {...props} open />);
    await flush();
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it("an open panel stays on its increment when the table switches", async () => {
    const api = { get: vi.fn(async () => fresh), post: vi.fn() };
    const { props, rerender } = renderLegacy(api);
    await flush();
    rerender(<ColumnsPanel {...props} increment="INC 4" />);
    await flush();
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(screen.getByText("INC 3 · everyone on the project sees these columns")).toBeTruthy();
  });
});

describe("ColumnsPanel columns ACC no longer lists", () => {
  it("lists them greyed with a hint, by saved label, and keeps them on save", async () => {
    const GONE = "7c5a2c1e-1111-2222-3333-444455556666";
    const view = { ...VIEW, columns: [...COLUMNS, col(GONE, "Old trade")] };
    const { api } = renderView({ view });
    const group = screen.getByRole("list", { name: "Hidden for this project" });
    const row = within(group).getByText("Old trade").closest("li");
    expect(row.textContent).toMatch(/No longer in ACC's field list/);
    expect(document.body.textContent).not.toContain(GONE);
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    const saved = api.put.mock.calls[0][1].columns;
    expect(saved.at(-1)).toMatchObject({ key: GONE, label: "Old trade", enabled: true });
  });
});

describe("ColumnsPanel keyboard reorder", () => {
  it("moving a column to the top keeps focus on the row and says where it went", () => {
    renderView();
    const up = screen.getByRole("button", { name: "Move Title up" });
    up.focus();
    fireEvent.click(up);
    const rows = within(screen.getByRole("list", { name: "Columns, in table order" })).getAllByRole("listitem");
    expect(rows[0].textContent).toContain("Title");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move Title down" }));
    expect(screen.getByText("Title moved to position 1 of 3")).toBeTruthy();
  });

  it("moving a column to the bottom keeps focus on the row", () => {
    renderView();
    const down = screen.getByRole("button", { name: "Move Title down" });
    down.focus();
    fireEvent.click(down);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move Title up" }));
    expect(screen.getByText("Title moved to position 3 of 3")).toBeTruthy();
  });

  it("a move in the middle keeps focus on the same arrow", () => {
    renderView({ view: { ...VIEW, columns: [col("customIdentifier", "RFI#"), col("title", "Title"), col("status", "Status"), col("dueDate", "Due")] } });
    const down = screen.getByRole("button", { name: "Move Title down" });
    down.focus();
    fireEvent.click(down);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Move Title down" }));
    expect(screen.getByText("Title moved to position 3 of 4")).toBeTruthy();
  });
});
