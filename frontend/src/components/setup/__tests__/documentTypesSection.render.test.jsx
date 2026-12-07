// @vitest-environment jsdom
// Setup "Document types" (submittals plan Task 11): the Submittals switch with its read check,
// refusals in words, and the NYA company / role picker (names only, preview before saving,
// the long client deadline, a timeout that may have saved).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import DocumentTypesSection from "../DocumentTypesSection.jsx";
import { ConflictError, TimeoutError } from "@/lib/api";

afterEach(cleanup);

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-/i;
const CODE = /submittals_unavailable|submittals_forbidden|sync_running|stale_options|presetCreated|companyKnown/;
const OFF = { id: "p", itemKinds: ["rfi"] };
const ON = { id: "p", itemKinds: ["rfi", "submittal"], kinds: { submittal: { detailCompleteAt: null, sourceName: "ACC" } } };
const OPTIONS = [
  { ref: "0.abcdef012345", name: "Unnamed company 1", seenWith: ["Jane Doe", "Raj Patel"], examples: ["00280", "00311"] },
  { ref: "1.abcdef012345", name: "Unnamed company 2", seenWith: ["Ann Lee"], examples: ["00412"] },
  { ref: "2.abcdef012345", name: "Unnamed company 3", seenWith: [], examples: ["00500", "00501"] },
];
const PARTIES = { version: 4, parties: [], options: OPTIONS, companyKnown: true };

function apiWith({ get, put } = {}) {
  return {
    get: vi.fn(get ?? (() => Promise.resolve(PARTIES))),
    put: vi.fn(put ?? (() => Promise.resolve({}))),
  };
}

function show(project, api, props = {}) {
  const onChanged = vi.fn().mockResolvedValue(null);
  const onToast = vi.fn();
  const out = render(
    <DocumentTypesSection api={api} project={project} canManage canEditSettings onChanged={onChanged} onToast={onToast} {...props} />
  );
  return { ...out, onChanged, onToast };
}

const conflict = (error) => new ConflictError(null, { error });

describe("DocumentTypesSection: the switch", () => {
  it("runs the read check, says so, and turns Submittals on", async () => {
    let answer;
    const api = apiWith({ put: () => new Promise((r) => (answer = r)) });
    const { onChanged, onToast } = show(OFF, api);
    expect(screen.getByText("RFIs")).toBeTruthy();
    expect(screen.getByText("Always on")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Submittals" }));
    expect(screen.getByText("Checking ACC access...")).toBeTruthy();
    expect(api.put).toHaveBeenCalledWith("/item-kinds", { kinds: ["rfi", "submittal"] }, { timeoutMs: 60000 });
    answer({ kinds: ["rfi", "submittal"], syncStarted: true, companyKnown: true, presetCreated: true });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(onToast).toHaveBeenCalledWith("Submittals are on. The first read from ACC has started.", "success");
  });

  it("says a refusal in words, never a code", async () => {
    for (const [code, words] of [
      ["submittals_unavailable", "This ACC project doesn't support submittals (BIM 360 projects don't)."],
      ["submittals_forbidden", "The connected ACC account can't read submittals."],
    ]) {
      cleanup();
      const api = apiWith({ put: () => Promise.reject(conflict(code)) });
      const { container } = show(OFF, api);
      fireEvent.click(screen.getByRole("switch", { name: "Submittals" }));
      expect(await screen.findByText(words)).toBeTruthy();
      expect(container.textContent).not.toMatch(CODE);
    }
  });

  it("says when the starting view could not be created", async () => {
    const api = apiWith({ put: () => Promise.resolve({ kinds: ["rfi", "submittal"], syncStarted: true, companyKnown: true, presetCreated: false }) });
    const { rerender, onChanged } = show(OFF, api);
    fireEvent.click(screen.getByRole("switch", { name: "Submittals" }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    rerender(<DocumentTypesSection api={api} project={ON} canManage canEditSettings onChanged={onChanged} />);
    expect(
      await screen.findByText("Submittals are on, but the starting view could not be created; open Edit views to add one.")
    ).toBeTruthy();
  });

  it("shows the first read while it runs, with the source's name", async () => {
    show(ON, apiWith());
    expect(
      screen.getByText("Reading submittals from ACC. The first read takes a few minutes; the list fills in as it goes.")
    ).toBeTruthy();
  });

  it("only Admins turn it on or off", () => {
    show(OFF, apiWith(), { canManage: false });
    expect(screen.getByRole("switch", { name: "Submittals" }).disabled).toBe(true);
    expect(screen.getByText("Only an Admin can turn document types on or off.")).toBeTruthy();
  });
});

describe("DocumentTypesSection: NYA's company or role", () => {
  it("lists names with their context only, never an id", async () => {
    const api = apiWith();
    const { container } = show(ON, api);
    expect(await screen.findByText("Unnamed company 1")).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith("/settings/nya-parties?kind=submittal", expect.anything());
    expect(screen.getByText("Seen with Jane Doe, Raj Patel · e.g. 00280, 00311")).toBeTruthy();
    expect(screen.getByText("Seen with Ann Lee · e.g. 00412")).toBeTruthy();
    expect(screen.getByText("e.g. 00500, 00501")).toBeTruthy();
    // the three unnamed options are told apart by their text
    const rows = screen.getAllByRole("checkbox").map((c) => c.closest("label").textContent);
    expect(new Set(rows).size).toBe(3);
    expect(container.textContent).not.toMatch(UUID);
    expect(container.textContent).not.toMatch(/abcdef012345/);
  });

  it("says only the connected person is matched when NYA's company is unknown", async () => {
    show(ON, apiWith({ get: () => Promise.resolve({ ...PARTIES, companyKnown: false }) }));
    expect(
      await screen.findByText(
        "Only submittals assigned to the connected person are matched; add NYA's company or role in setup."
      )
    ).toBeTruthy();
  });

  it("shows the preview counts before saving, then the saved counts", async () => {
    const api = apiWith({
      get: (path) =>
        path.includes("/preview")
          ? Promise.resolve({ marked: 12, unmarked: 0, regrouped: 3, rescoped: 0 })
          : Promise.resolve(PARTIES),
      put: () => Promise.resolve({ version: 5, parties: [], marked: 12, unmarked: 0, regrouped: 3, rescoped: 0 }),
    });
    show(ON, api);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Unnamed company 2/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("This marks 12 submittals as NYA's (0 unmarked). Save?")).toBeTruthy();
    const preview = api.get.mock.calls.find(([p]) => p.includes("/preview"));
    expect(preview[0]).toBe("/settings/nya-parties/preview?kind=submittal&refs=1.abcdef012345");
    expect(preview[1]).toEqual({ timeoutMs: 120000 });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put).toHaveBeenCalledWith(
      "/settings/nya-parties?kind=submittal",
      { version: 4, refs: ["1.abcdef012345"] },
      { timeoutMs: 120000 }
    );
    expect(await screen.findByText("Saved. 12 submittals newly marked as NYA's, 0 unmarked.")).toBeTruthy();
  });

  async function saveFailing(err) {
    const api = apiWith({
      get: (path) => (path.includes("/preview") ? Promise.resolve({ marked: 1, unmarked: 0 }) : Promise.resolve(PARTIES)),
      put: () => Promise.reject(err),
    });
    const out = show(ON, api);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Unnamed company 1/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    return out;
  }

  it("a running sync: not saved, in words", async () => {
    const { container } = await saveFailing(conflict("sync_running"));
    expect(
      await screen.findByText("Submittals are being read from ACC right now; your choice was not saved. Try again in a minute.")
    ).toBeTruthy();
    expect(container.textContent).not.toMatch(CODE);
  });

  it("a client timeout may have saved: never says not saved", async () => {
    const { container } = await saveFailing(new TimeoutError(120000));
    expect(await screen.findByText("The save may have gone through. Reload the page to check before trying again.")).toBeTruthy();
    expect(container.textContent).not.toMatch(/not saved/);
  });
});

describe("DocumentTypesSection: NYA review time", () => {
  const routed = (days, put) =>
    apiWith({
      get: (path) => (path.startsWith("/settings/review-days") ? Promise.resolve({ reviewBusinessDays: days }) : Promise.resolve(PARTIES)),
      put,
    });

  it("shows the stored business days with the help line, under the NYA parties picker", async () => {
    const api = routed(21);
    show(ON, api);
    const input = await screen.findByRole("spinbutton", { name: "NYA review time" });
    expect(input.value).toBe("21");
    expect(api.get).toHaveBeenCalledWith("/settings/review-days?kind=submittal", expect.anything());
    expect(screen.getByText("business days (Mon-Fri)")).toBeTruthy();
    expect(screen.getByText("Due date = Received by NYA + this many business days. Holidays are not skipped.")).toBeTruthy();
    // nothing to save until it changes
    expect(screen.queryByRole("button", { name: "Save review time" })).toBeNull();
  });

  it("saves a new value and says who it reaches", async () => {
    const api = routed(21, () => Promise.resolve({ reviewBusinessDays: 15 }));
    const { onToast } = show(ON, api);
    fireEvent.change(await screen.findByRole("spinbutton", { name: "NYA review time" }), { target: { value: "15" } });
    fireEvent.click(screen.getByRole("button", { name: "Save review time" }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith("/settings/review-days?kind=submittal", { reviewBusinessDays: 15 }, expect.anything())
    );
    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith(
        "NYA review time saved: 15 business days. Everyone on this project sees the new due dates.",
        "success"
      )
    );
    expect(screen.queryByRole("button", { name: "Save review time" })).toBeNull();
  });

  it("refuses a value outside 1-90 before sending, and says a server refusal in words", async () => {
    const api = routed(21, () => Promise.reject(Object.assign(new Error("422"), { status: 422, body: { error: "bad_review_days" } })));
    const { container } = show(ON, api);
    const input = await screen.findByRole("spinbutton", { name: "NYA review time" });
    fireEvent.change(input, { target: { value: "91" } });
    expect(screen.getByText("Enter a whole number of business days from 1 to 90.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save review time" }).disabled).toBe(true);
    fireEvent.change(input, { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Save review time" }));
    expect(await screen.findByText("Enter a whole number of business days from 1 to 90.")).toBeTruthy();
    expect(container.textContent).not.toMatch(/bad_review_days/);
  });

  it("a failed load says so with Try again", async () => {
    const api = apiWith({
      get: (path) => (path.startsWith("/settings/review-days") ? Promise.reject(new Error("down")) : Promise.resolve(PARTIES)),
    });
    show(ON, api);
    expect(await screen.findByText("Couldn't load the NYA review time.")).toBeTruthy();
  });

  it("is not shown without edit_settings", () => {
    const api = routed(21);
    show(ON, api, { canEditSettings: false });
    expect(screen.queryByText("NYA review time")).toBeNull();
  });
});
