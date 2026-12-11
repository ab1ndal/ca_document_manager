// @vitest-environment jsdom
// The Table columns panel: opens on the view shown in the table, says who a save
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

  it("columnsPanel saves through the view PUT only", async () => {
    const post = vi.fn();
    const { props } = renderView({ api: { put: vi.fn(async (_p, body) => ({ ...VIEW, ...body, version: 5 })), get: vi.fn(), post } });
    const { api } = props;
    fireEvent.click(showSwitch("Status"));
    await act(async () => fireEvent.click(saveButton()));
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(api.put.mock.calls[0][0]).toBe("/views/v1");
    expect(post).not.toHaveBeenCalled();
    expect(api.get).not.toHaveBeenCalled(); // no increments config read, before or after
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

describe("ColumnsPanel removing ACC columns", () => {
  const removeButton = (name) => screen.queryByRole("button", { name: `Remove ${name} from this view` });
  it("a ✕ only on ACC columns that aren't required; removed, the field is offered under Add column, saved without it", async () => {
    const { api } = renderView();
    expect(removeButton("RFI#")).toBeNull();
    expect(removeButton("Title")).toBeNull();
    const x = removeButton("Status");
    expect(x.getAttribute("title")).toBe("Remove from this view");
    fireEvent.click(x);
    expect(screen.queryByRole("switch", { name: "Show Status" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Add column/ }));
    fireEvent.click(screen.getByRole("button", { name: /Workflow fields/ }));
    expect(screen.getByRole("button", { name: "Add Status column" })).toBeTruthy();
    await act(async () => fireEvent.click(saveButton()));
    expect(api.put.mock.calls[0][1].columns.map((c) => c.key)).not.toContain("status");
  });

  it("a required column saved off keeps its switch but never gets the ✕", () => {
    const view = { ...VIEW, columns: [col("customIdentifier", "RFI#"), col("title", "Title", { enabled: false }), col("dueDate", "Due", { enabled: false }), col("status", "Status")] };
    renderView({ view });
    expect(showSwitch("Title")).toBeTruthy(); // saved off: a switch, not the lock
    expect(removeButton("Title")).toBeNull();
    expect(removeButton("Due")).toBeNull();
    expect(removeButton("Status")).toBeTruthy();
  });

  it("removing moves focus to the next row's ✕ (else Add column) and says so", () => {
    const fieldSource = { catalog: { ...SOURCE.catalog, fields: [...SOURCE.catalog.fields, { key: "location", name: "Location", origin: "builtin", category: "location" }] } };
    const view = { ...VIEW, columns: [...COLUMNS, col("location", "Location")] };
    renderView({ view, fieldSource });
    fireEvent.click(removeButton("Status"));
    expect(document.activeElement).toBe(removeButton("Location"));
    expect(screen.getByText("Status removed from this view")).toBeTruthy();
    fireEvent.click(removeButton("Location"));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: /Add column/ }));
    expect(screen.getByText("Location removed from this view")).toBeTruthy();
  });

  it("a column ACC no longer lists can be removed too; setup-hidden ones can't", async () => {
    const GONE = "7c5a2c1e-1111-2222-3333-444455556666";
    const view = { ...VIEW, columns: [...COLUMNS, col(GONE, "Old trade")] };
    const { api } = renderView({ view });
    expect(removeButton("Discipline")).toBeNull(); // hidden in setup: kept
    fireEvent.click(removeButton("Old trade"));
    expect(screen.queryByText("Old trade")).toBeNull();
    await act(async () => fireEvent.click(saveButton()));
    const keys = api.put.mock.calls[0][1].columns.map((c) => c.key);
    expect(keys).not.toContain(GONE);
    expect(keys).toContain(UUID);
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

// ---------------------------------------------------------------- NYA columns in the panel

const NYA_HOT = { id: "hot", key: "nya:hot", name: "Hot", type: "text", scope: "view", viewId: "v3", options: [], version: 2 };
const NYA_STATUS = {
  id: "st2", key: "nya:st2", name: "NYA status", type: "choice", scope: "view", viewId: "v2", version: 1,
  options: [{ id: "o1", label: "Drafting", retired: false }, { id: "o2", label: "Uploaded", retired: false }],
};
const NYA_HOT2 = { id: "hot2", key: "nya:hot2", name: "hot", type: "text", scope: "view", viewId: "v2", options: [], version: 1 };
const INC3 = {
  ...VIEW, id: "v3", name: "INC 3", visibility: "shared", canEdit: true, version: 7,
  columns: [col("title", "Title"), col("status", "Status"), col("nya:hot", "Hot", { type: "nya-text" }), col("nya:old", "Old notes", { type: "nya-notes" })],
};
const INC2 = { ...VIEW, id: "v2", name: "INC 2", visibility: "shared", canEdit: true, version: 3, columns: [] };
const NYA_SOURCE = { ...SOURCE, internal: [NYA_HOT, NYA_STATUS, NYA_HOT2] };
const LAYOUT = {
  id: "inc3-log", name: "INC 3 log", description: "UCSF's INC 3 RFI log format",
  presetColumns: [
    { name: "Hot RFIs", type: "text", options: [], onView: false },
    { name: "INFO/NMA/ACD/RFI", type: "choice", options: [{ label: "INFO" }, { label: "NMA" }], onView: false },
    { name: "Hot", type: "text", options: [], onView: true },
  ],
};

function renderNya(over = {}, { layouts = [LAYOUT], post } = {}) {
  const api = {
    put: vi.fn(),
    get: vi.fn(async (path) => {
      if (path.endsWith("/log-layouts")) {
        if (layouts instanceof Error) throw layouts;
        return { layouts: typeof layouts === "function" ? layouts() : layouts };
      }
      return { views: [] };
    }),
    post: vi.fn(post ?? (async () => ({}))),
    patch: vi.fn(),
  };
  const props = {
    open: true, api, view: INC3, fieldSource: NYA_SOURCE, fieldsFailed: false, canSettings: true, views: [INC3, INC2],
    onClose: vi.fn(), onSaved: vi.fn(), onChanged: vi.fn(), onToast: vi.fn(), onMore: vi.fn(),
    onOpenSetupFields: vi.fn(), onReloadFields: vi.fn(), onInternalColumns: vi.fn(), ...over,
  };
  render(<ColumnsPanel {...props} />);
  return { api, props };
}
const flush = () => act(async () => {});

describe("ColumnsPanel: NYA columns", () => {
  it("lists the view's NYA column with the NYA badge, and an archived one with Take off this view", async () => {
    renderNya();
    await flush();
    expect(showSwitch("Hot")).toBeTruthy();
    expect(screen.getAllByText("NYA").length).toBeGreaterThan(0);
    const archived = screen.getByRole("list", { name: "Archived NYA columns" });
    expect(within(archived).getByText("Old notes")).toBeTruthy();
    expect(within(archived).getByText("Archived")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Take Hot off this view" })).toBeNull();
    // NYA columns keep Show / Archive: no ✕ on them, on the archived one either
    expect(screen.queryByRole("button", { name: "Remove Hot from this view" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Remove Old notes from this view" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove Status from this view" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Take Old notes off this view" }));
    expect(screen.queryByRole("list", { name: "Archived NYA columns" })).toBeNull();
    expect(saveButton().disabled).toBe(false); // the key left the draft; Save writes it
  });

  it("Staff on a PM's shared view sees the PM line and no button", async () => {
    renderNya({ view: { ...INC3, canEdit: false }, canSettings: false });
    await flush();
    expect(screen.getByText("A PM can add NYA columns to this view.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New NYA column" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Add the INC 3 log/ })).toBeNull();
  });

  it("create sends the full draft in addTo.columns and adopts the returned view (no second PUT)", async () => {
    const created = { ...NYA_HOT, id: "notes", key: "nya:notes", name: "Notes", type: "notes", version: 1 };
    const returned = { ...INC3, version: 8, columns: [...INC3.columns, col("nya:notes", "Notes", { type: "nya-notes" })] };
    const { api, props } = renderNya({}, { post: async () => ({ column: created, view: returned }) });
    await flush();
    fireEvent.click(showSwitch("Status")); // a pending draft change
    fireEvent.click(screen.getByRole("button", { name: "New NYA column" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Notes" } });
    fireEvent.click(screen.getByRole("radio", { name: /^Notes/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Add column" }));
    });
    const [path, body] = api.post.mock.calls[0];
    expect(path).toBe("/internal-columns");
    expect(body).toMatchObject({ name: "Notes", type: "notes", scope: "view", viewId: "v3", addTo: { viewId: "v3", version: 7 } });
    expect(body.addTo.columns.find((c) => c.key === "status").enabled).toBe(false);
    expect(api.put).not.toHaveBeenCalled();
    expect(props.onInternalColumns).toHaveBeenCalledWith([created]);
    expect(props.onChanged).toHaveBeenCalledWith(returned);
    expect(screen.getByText("Notes added to INC 3.")).toBeTruthy();
    expect(saveButton().disabled).toBe(true); // nothing left unsaved
  });

  it("add from another view lists source columns, disables names already here, sends one copy request", async () => {
    const created = [{ ...NYA_STATUS, id: "st3", key: "nya:st3", viewId: "v3" }];
    const { api } = renderNya({}, { post: async () => ({ created, skipped: [], view: { ...INC3, version: 8 } }) });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add from another view" }));
    expect(screen.getByText("Copies the column and its options, not the values. They go on INC 3.")).toBeTruthy();
    expect(screen.getByText("Choice · Options: Drafting, Uploaded")).toBeTruthy();
    const taken = screen.getByRole("checkbox", { name: /hot/ });
    expect(taken.disabled).toBe(true);
    expect(screen.getByText("Already on this view")).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: /NYA status/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy column" }));
    });
    expect(api.post).toHaveBeenCalledTimes(1);
    const [path, body] = api.post.mock.calls[0];
    expect(path).toBe("/views/v3/internal-columns/copy");
    expect(body).toMatchObject({ sourceIds: ["st2"], version: 7 });
    expect(body.columns.map((c) => c.key)).toEqual(INC3.columns.map((c) => c.key));
    expect(screen.getByText("Added NYA status.")).toBeTruthy();
  });

  it("copied and skipped names are shown", async () => {
    renderNya({}, { post: async () => ({ created: [], skipped: ["NYA status"], view: INC3 }) });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add from another view" }));
    fireEvent.click(screen.getByRole("checkbox", { name: /NYA status/ }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Copy column" }));
    });
    expect(screen.getByText("Not copied: NYA status (this view already has one).")).toBeTruthy();
  });

  it("layout dialog names the format, lists columns with types and options, skips names on the view, one preset request", async () => {
    const created = [{ ...NYA_HOT, id: "hot-rfis", key: "nya:hot-rfis", name: "Hot RFIs" }];
    const { api, props } = renderNya({}, { post: async () => ({ created, skipped: ["Hot"], view: { ...INC3, version: 8 } }) });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add the INC 3 log's columns" }));
    const dialog = screen.getAllByRole("dialog").at(-1);
    expect(within(dialog).getByText(/UCSF's INC 3 RFI log format/)).toBeTruthy();
    expect(within(dialog).getByText("Choice · Options: INFO, NMA")).toBeTruthy();
    expect(within(dialog).getByText("Already on this view, skipped")).toBeTruthy();
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Add 2 columns" }));
    });
    const [path, body] = api.post.mock.calls[0];
    expect(path).toBe("/views/v3/internal-columns/preset");
    expect(body).toMatchObject({ layout: "inc3-log", version: 7 });
    expect(body.columns).toHaveLength(INC3.columns.length);
    expect(props.onChanged).toHaveBeenCalledWith({ ...INC3, version: 8 });
    expect(screen.getByText("Added Hot RFIs. Already on this view: Hot.")).toBeTruthy();
  });

  it("layout action hidden without rights, with an empty layout list and with a null list (older server)", async () => {
    renderNya({ view: { ...INC3, canEdit: false } });
    await flush();
    expect(screen.queryByRole("button", { name: /Add the INC 3 log/ })).toBeNull();
    cleanup();
    renderNya({}, { layouts: [] });
    await flush();
    expect(screen.queryByRole("button", { name: /Add the INC 3 log/ })).toBeNull();
    cleanup();
    renderNya({}, { layouts: Object.assign(new Error("nf"), { status: 404 }) });
    await flush();
    expect(screen.queryByRole("button", { name: /Add the INC 3 log/ })).toBeNull();
    expect(screen.getByRole("button", { name: "New NYA column" })).toBeTruthy();
  });

  it("layout_not_enabled answer shows the sentence and removes the action", async () => {
    let list = [LAYOUT];
    const err = Object.assign(new Error("400"), { status: 400, body: { error: "layout_not_enabled" } });
    renderNya({}, { layouts: () => list, post: async () => { list = []; throw err; } });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add the INC 3 log's columns" }));
    const dialog = screen.getAllByRole("dialog").at(-1);
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Add 2 columns" }));
    });
    expect(screen.getByText("This project no longer uses the INC 3 log format.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add the INC 3 log's columns" })).toBeNull();
  });

  it("stale view on create offers Reload and keeps the dialog values", async () => {
    const newer = { ...INC3, version: 9 };
    const err = Object.assign(new Error("409"), { status: 409, body: { error: "stale_view", view: newer } });
    const { props } = renderNya({}, { post: async () => { throw err; } });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "New NYA column" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Hot RFIs" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Add column" }));
    });
    expect(screen.getByText("This view changed since you opened the panel. Reload it to add the column.")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Reload view" }));
    });
    expect(props.onChanged).toHaveBeenCalledWith(newer);
    expect(screen.getByLabelText("Name").value).toBe("Hot RFIs");
  });

  it("archive asks first, then archives with the column's version", async () => {
    const { api, props } = renderNya({}, { post: async () => ({ ...NYA_HOT, archivedAt: "2026-12-05T00:00:00Z", version: 3 }) });
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Edit NYA column Hot" }));
    fireEvent.click(screen.getByRole("button", { name: "Archive column" }));
    expect(screen.getByText("Archive Hot?")).toBeTruthy();
    expect(screen.getByText(/It disappears from every view. Its values are kept/)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Archive column" }));
    });
    expect(api.post).toHaveBeenCalledWith("/internal-columns/hot/archive", { version: 2 }, expect.anything());
    expect(props.onInternalColumns).toHaveBeenCalledWith([{ ...NYA_HOT, archivedAt: "2026-12-05T00:00:00Z", version: 3 }]);
    expect(screen.getByText("Hot archived. Its values are kept.")).toBeTruthy();
  });

  it("no id text is rendered", async () => {
    renderNya();
    await flush();
    fireEvent.click(screen.getByRole("button", { name: "Add from another view" }));
    expect(document.body.textContent).not.toMatch(/nya:|\bst2\b|\bo1\b|\bv3\b/);
  });
});

describe("ColumnsPanel: the view's rule, read-only", () => {
  const PRESET = { preset: "label", v: 1, tagSet: "inc", value: 3, where: ["field", "type", "title"] };
  const SENTENCE = "RFIs labelled INC 3 in Increment (the label field), the type or the title.";

  it("a Staff member (no edit rights) sees the open view's sentence, without a Change action", () => {
    const shared = { ...VIEW, visibility: "shared", canEdit: false, canEditBase: false, baseFilter: PRESET, rulePreset: PRESET, baseSummary: SENTENCE };
    renderView({ view: shared });
    const box = screen.getByTestId("columns-rule");
    expect(box.textContent).toContain("What this view lists");
    expect(box.textContent).toContain(SENTENCE);
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
  });

  it("a view with no rule reads 'Every RFI NYA took part in.'", () => {
    renderView();
    expect(screen.getByTestId("columns-rule").textContent).toContain("Every RFI NYA took part in.");
  });
});
