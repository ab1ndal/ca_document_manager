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

    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    const [path, body] = api.put.mock.calls[0];
    expect(path).toBe("/views/v1");
    expect(body.columns.map((c) => c.key)).toContain(UUID);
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
    fireEvent.click(showSwitch("Status"));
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
