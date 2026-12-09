// @vitest-environment jsdom
// Setup → Fields: each field and option has a "Show" switch (on = shown), and the section
// reports how many fields still need a name (the setup checklist's optional step).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import FieldsSection from "../FieldsSection.jsx";
import { ConflictError, NotFoundError } from "@/lib/api";
import { FIELDS_UNAVAILABLE } from "@/lib/setupChecklist";

afterEach(cleanup);

const LOC = "6f1c2d3e-4a5b-4c6d-8e7f-0a1b2c3d4e5f";
const OPT = "11111111-2222-4333-8444-555555555555";

const catalog = (over = {}) => ({
  projectId: "p1",
  version: 7,
  fields: [
    { key: "status", origin: "builtin", name: "Status", hidden: false },
    { key: "dueDate", origin: "builtin", name: "Due date", hidden: true },
    {
      key: "area",
      origin: "custom",
      name: "Area",
      nameSource: "manual",
      valueKind: "options",
      hidden: false,
      usage: { rfis: 3, examples: ["0100"] },
      options: [{ id: OPT, name: "North", hidden: true, usage: { rfis: 1, examples: ["0100"] } }],
    },
    { key: LOC, origin: "custom", name: null, valueKind: "text", hidden: false, usage: { rfis: 5, examples: ["0123"] }, options: [] },
  ],
  ...over,
});

function stubApi(cat = catalog()) {
  return {
    get: vi.fn().mockResolvedValue(cat),
    patch: vi.fn().mockImplementation(async (_path, change) => ({
      ...cat,
      version: cat.version + 1,
      fields: cat.fields.map((f) => (f.key === "area" ? { ...f, hidden: change.hidden } : f)),
    })),
  };
}

describe("FieldsSection Show switch", () => {
  it("shows a switch that is on for a shown field and off for a hidden one", async () => {
    render(<FieldsSection api={stubApi()} canEdit onToast={() => {}} />);
    const area = await screen.findByRole("switch", { name: "Show Area" });
    expect(area.getAttribute("aria-checked")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: /1 option/ }));
    const north = screen.getByRole("switch", { name: "Show North in Area" });
    expect(north.getAttribute("aria-checked")).toBe("false");
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByText("Hide")).toBeNull();
  });

  it("turning a field off sends hidden: true, turning it on sends hidden: false", async () => {
    const api = stubApi();
    render(<FieldsSection api={api} canEdit onToast={() => {}} />);
    fireEvent.click(await screen.findByRole("switch", { name: "Show Area" }));
    await waitFor(() => expect(api.patch).toHaveBeenCalledTimes(1));
    expect(api.patch.mock.calls[0][1]).toEqual({ hidden: true, version: 7 });

    const api2 = stubApi();
    cleanup();
    render(<FieldsSection api={api2} canEdit onToast={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: /built-in fields/i }));
    fireEvent.click(screen.getByRole("switch", { name: "Show Due date" }));
    await waitFor(() => expect(api2.patch).toHaveBeenCalledTimes(1));
    expect(api2.patch.mock.calls[0][1]).toEqual({ hidden: false, version: 7 });
  });

  it("has the Fields anchor and says where showing applies", async () => {
    const { container } = render(<FieldsSection api={stubApi()} canEdit onToast={() => {}} />);
    await screen.findByRole("switch", { name: "Show Area" });
    expect(container.querySelector("section#fields")).not.toBeNull();
    expect(container.textContent).toMatch(/every table, the RFI panel and exports for this project/);
  });

  it("reports the number of fields missing names, and null when the fields fail to load", async () => {
    const onMissingNames = vi.fn();
    render(<FieldsSection api={stubApi()} canEdit onToast={() => {}} onMissingNames={onMissingNames} />);
    await waitFor(() => expect(onMissingNames).toHaveBeenLastCalledWith(1));

    cleanup();
    const failing = vi.fn();
    const api = { get: vi.fn().mockRejectedValue(new Error("down")), patch: vi.fn() };
    render(<FieldsSection api={api} canEdit onToast={() => {}} onMissingNames={failing} />);
    await waitFor(() => expect(failing).toHaveBeenLastCalledWith(null));
  });

  it("reports checking while it reloads, and null (not the old count) when the reload fails", async () => {
    const onMissingNames = vi.fn();
    let reload;
    const api = {
      get: vi
        .fn()
        .mockResolvedValueOnce(catalog())
        .mockImplementationOnce(() => new Promise((_res, rej) => { reload = rej; })),
      patch: vi.fn().mockResolvedValue({}), // no catalog in the answer: the section reloads
    };
    render(<FieldsSection api={api} canEdit onToast={() => {}} onMissingNames={onMissingNames} />);
    await waitFor(() => expect(onMissingNames).toHaveBeenLastCalledWith(1));
    fireEvent.click(screen.getByRole("switch", { name: "Show Area" }));
    await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(onMissingNames).toHaveBeenLastCalledWith(undefined));
    reload(new Error("down"));
    await waitFor(() => expect(onMissingNames).toHaveBeenLastCalledWith(null));
  });

  it("reports the fields list as unavailable on a server without it (no false 'couldn't check')", async () => {
    const onMissingNames = vi.fn();
    const api = { get: vi.fn().mockRejectedValue(new NotFoundError({})), patch: vi.fn() };
    render(<FieldsSection api={api} canEdit onToast={() => {}} onMissingNames={onMissingNames} />);
    await screen.findByText(/isn't available on this server yet/);
    // the report is a passive effect: it may run just after the text is on screen
    await waitFor(() => expect(onMissingNames).toHaveBeenLastCalledWith(FIELDS_UNAVAILABLE));
    expect(FIELDS_UNAVAILABLE).toBeTruthy();
    expect(onMissingNames).not.toHaveBeenCalledWith(null);
  });
});

describe("FieldsSection ACC export import per kind", () => {
  const subCatalog = {
    projectId: "p1",
    itemKind: "submittal",
    version: 3,
    fields: [{ key: "status", origin: "builtin", name: "Status", hidden: false }],
  };
  const preview = {
    kind: "submittal",
    dryRun: true,
    rows: 8,
    joined: 7,
    changed: 0,
    companiesNamed: 2,
    rolesNamed: 1,
    peopleNamed: 5,
    peopleCompanies: 0,
    conflicts: [],
    fieldChecks: [{ header: "PHASE", field: "PHASE", status: "match" }],
    fieldNotes: ['The ACC field "Cost Code" has no column in this export'],
    fieldsNamed: 0,
    optionsNamed: 0,
    columns: [],
    kept: [],
  };

  it("offers the import for submittals and posts it with the kind", async () => {
    const api = {
      get: vi.fn().mockResolvedValue(subCatalog),
      patch: vi.fn(),
      postForm: vi
        .fn()
        .mockResolvedValueOnce(preview)
        .mockResolvedValueOnce({ ...preview, dryRun: false }),
    };
    const onToast = vi.fn();
    const { container } = render(<FieldsSection api={api} canEdit onToast={onToast} kind="submittal" />);
    await screen.findByRole("button", { name: "Import ACC export" });
    expect(container.textContent).toMatch(/Submittals → Export → Excel/);
    expect(container.textContent).toMatch(/ACC sends submittal custom fields with their names/);
    const input = container.querySelector('input[type="file"]');
    fireEvent.change(input, { target: { files: [new File(["x"], "Submittals.xlsx")] } });
    await screen.findByText("This export names 2 companies, 1 role and 5 people; no conflicts.");
    expect(api.postForm.mock.calls[0][0]).toBe("/fields/import?kind=submittal");
    expect(screen.getByText("Custom fields: 1 of 1 column match the fields ACC sends by name.")).toBeTruthy();
    expect(screen.getByText('The ACC field "Cost Code" has no column in this export')).toBeTruthy();
    expect(screen.getByText("Names this project already has are never replaced.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply names" }));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith("Named 2 companies, 1 role and 5 people.", "success"));
    expect(api.postForm.mock.calls[1][0]).toBe("/fields/import?kind=submittal");
  });

  it("keeps the RFI import posting with the RFI kind", async () => {
    const api = { ...stubApi(), postForm: vi.fn().mockResolvedValue({ dryRun: true, fieldsNamed: 1, optionsNamed: 0, conflicts: [] }) };
    const { container } = render(<FieldsSection api={api} canEdit onToast={() => {}} />);
    await screen.findByRole("button", { name: "Import ACC export" });
    expect(container.textContent).toMatch(/RFIs → Export → Excel/);
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [new File(["x"], "log.xlsx")] } });
    await screen.findByText("This export names 1 field and 0 options; no conflicts.");
    expect(api.postForm.mock.calls[0][0]).toBe("/fields/import?kind=rfi");
    expect(screen.getByText("Names you gave by hand are never replaced.")).toBeTruthy();
  });

  it("a running sync (409 sync_running) is said in words, the import keeps its 60 s budget", async () => {
    const api = { ...stubApi(), postForm: vi.fn().mockRejectedValue(new ConflictError(null, { error: "sync_running" })) };
    const { container } = render(<FieldsSection api={api} canEdit onToast={() => {}} />);
    await screen.findByRole("button", { name: "Import ACC export" });
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [new File(["x"], "log.xlsx")] } });
    await screen.findByText("A sync is running; try again in a minute.");
    expect(api.postForm.mock.calls[0][2]).toEqual({ timeoutMs: 60000 });
  });
});
