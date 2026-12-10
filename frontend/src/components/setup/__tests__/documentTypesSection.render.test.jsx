// @vitest-environment jsdom
// (the NYA picker moved to "What counts as NYA"; its own tests render it directly)
// Setup "Document types": RFIs and Submittals as equal rows (switches, the last one on stays on),
// the ACC read check (never run / refused in words with "Turn off ..."), the NYA company / role
// picker (names only, preview before saving, a timeout that may have saved) and each type's NYA
// review time (business days; an unsaved default said as such).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import DocumentTypesSection, { NyaPartiesPicker } from "../DocumentTypesSection.jsx";
import { ConflictError, TimeoutError } from "@/lib/api";

afterEach(cleanup);

const UUID = /[0-9a-f]{8}-[0-9a-f]{4}-/i;
const CODE = /submittals_unavailable|submittals_forbidden|sync_running|stale_options|presetCreated|companyKnown/;
const OFF = { id: "p", itemKinds: ["rfi"] };
// can sync: turning a type on runs the ACC read check first
const SYNCABLE_OFF = {
  ...OFF,
  status: "active",
  connection: { connected: true, accountName: "Jane Doe" },
  platformProject: { id: "b.1", name: "Tower" },
};
const ON = { id: "p", itemKinds: ["rfi", "submittal"], kinds: { submittal: { detailCompleteAt: null, sourceName: "ACC" } } };
const OPTIONS = [
  { ref: "0.abcdef012345", name: "Unnamed company 1", seenWith: ["Jane Doe", "Raj Patel"], examples: ["00280", "00311"] },
  { ref: "1.abcdef012345", name: "Unnamed company 2", seenWith: ["Ann Lee"], examples: ["00412"] },
  { ref: "2.abcdef012345", name: "Unnamed company 3", seenWith: [], examples: ["00500", "00501"] },
];
const PARTIES = { version: 4, parties: [], options: OPTIONS, companyKnown: true };

function apiWith({ get, put, post } = {}) {
  return {
    get: vi.fn(get ?? (() => Promise.resolve(PARTIES))),
    put: vi.fn(put ?? (() => Promise.resolve({}))),
    post: vi.fn(post ?? (() => Promise.resolve({}))),
  };
}

function showPicker(api) {
  const onChanged = vi.fn().mockResolvedValue(null);
  const onToast = vi.fn();
  const out = render(<NyaPartiesPicker api={api} companyKnown={null} onToast={onToast} />);
  return { ...out, onChanged, onToast };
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
    const { onChanged, onToast } = show(SYNCABLE_OFF, api);
    // RFIs are a row like Submittals; the only type on can't be switched off
    expect(screen.getByRole("switch", { name: "RFIs" }).disabled).toBe(true);
    expect(screen.getByText("At least one document type stays on.")).toBeTruthy();
    fireEvent.click(screen.getByRole("switch", { name: "Submittals" }));
    expect(screen.getByText("Checking ACC access...")).toBeTruthy();
    expect(api.put).toHaveBeenCalledWith("/item-kinds", { kinds: ["rfi", "submittal"] }, { timeoutMs: 60000 });
    answer({ kinds: ["rfi", "submittal"], syncStarted: true, companyKnown: true, presetCreated: true });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(onToast).toHaveBeenCalledWith("Submittals are on. The first read from ACC has started.", "success");
  });

  it("a project that can't sync yet: says Turning on..., never that ACC is checked", async () => {
    const api = apiWith({ put: () => new Promise(() => {}) });
    show(OFF, api);
    fireEvent.click(screen.getByRole("switch", { name: "Submittals" }));
    expect(screen.getByText("Turning on...")).toBeTruthy();
    expect(screen.queryByText("Checking ACC access...")).toBeNull();
  });

  it("someone else changed the types meanwhile (409 kinds_changed): says so and re-reads the project", async () => {
    const api = apiWith({ put: () => Promise.reject(conflict("kinds_changed")) });
    const { container, onChanged } = show(OFF, api);
    fireEvent.click(screen.getByRole("switch", { name: "Submittals" }));
    expect(
      await screen.findByText("Someone else changed the document types. The page has been refreshed; try again.")
    ).toBeTruthy();
    await waitFor(() => expect(onChanged).toHaveBeenCalledTimes(1));
    expect(container.textContent).not.toMatch(/kinds_changed/);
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
    expect(screen.getByRole("switch", { name: "RFIs" }).disabled).toBe(true);
    expect(screen.getByText("Only an Admin can turn document types on or off.")).toBeTruthy();
  });

  it("turns RFIs off after a confirm naming them, keeping Submittals on", async () => {
    const api = apiWith({ put: () => Promise.resolve({ kinds: ["submittal"], syncStarted: false }) });
    const { onChanged, onToast } = show(ON, api);
    fireEvent.click(screen.getByRole("switch", { name: "RFIs" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Turn off RFIs?")).toBeTruthy();
    expect(
      within(dialog).getByText(
        "The RFIs already read stay stored. The RFIs page, its sync and its exports go away until an Admin turns them on again."
      )
    ).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/item-kinds", { kinds: ["submittal"] }, { timeoutMs: 60000 }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(onToast).toHaveBeenCalledWith("RFIs are off. The RFIs already read stay stored.", "success");
  });

  it("turns RFIs back on in the app's order; unchecked when the project can't sync yet", async () => {
    const api = apiWith({ put: () => Promise.resolve({ kinds: ["rfi", "submittal"], syncStarted: false, checkPending: true }) });
    const { onToast } = show({ id: "p", itemKinds: ["submittal"], kinds: ON.kinds }, api);
    expect(screen.getByRole("switch", { name: "Submittals" }).disabled).toBe(true); // the last one on
    fireEvent.click(screen.getByRole("switch", { name: "RFIs" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/item-kinds", { kinds: ["rfi", "submittal"] }, { timeoutMs: 60000 }));
    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith(
        "RFIs are on. ACC access is checked and the first read starts once ACC is connected and the ACC project is chosen.",
        "success"
      )
    );
  });
});

describe("DocumentTypesSection: the ACC read check", () => {
  const withChecks = (checks, project = ON) => ({ ...project, itemKindChecks: checks });

  it("asks for a check never run, runs it and re-reads the project", async () => {
    const api = apiWith({ post: () => Promise.resolve({ kind: "rfi", ok: true, code: null, at: "2026-12-08T10:00:00Z", enabled: true, canTurnOff: true }) });
    const { onChanged } = show(withChecks({ rfi: null, submittal: { ok: true, code: null, at: "2026-12-08T09:00:00Z" } }), api, { canEditSettings: false });
    expect(screen.getByText("On · ACC access not checked yet.")).toBeTruthy();
    expect(screen.getByText("On · the connected account can read submittals.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Check ACC access" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/item-kinds/check?kind=rfi", undefined, { timeoutMs: 60000 }));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
    expect(await screen.findByText("On · the connected account can read RFIs.")).toBeTruthy();
  });

  it("says a refusal in words and offers to turn the type off", async () => {
    const api = apiWith({ put: () => Promise.resolve({ kinds: ["rfi"], syncStarted: false }) });
    const { container } = show(
      withChecks({ rfi: { ok: true, code: null, at: "x" }, submittal: { ok: false, code: "submittals_forbidden", at: "x" } }),
      api,
      { canEditSettings: false }
    );
    expect(screen.getByText("ACC doesn't allow the connected account to read submittals on this project.")).toBeTruthy();
    expect(container.textContent).not.toMatch(CODE);
    expect(screen.getAllByRole("button", { name: "Check again" })).toHaveLength(2); // one per type
    fireEvent.click(screen.getByRole("button", { name: "Turn off Submittals" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/item-kinds", { kinds: ["rfi"] }, { timeoutMs: 60000 }));
  });

  it("no Turn off for the only type on", () => {
    show(withChecks({ rfi: { ok: false, code: "rfis_forbidden", at: "x" } }, OFF), apiWith(), { canEditSettings: false });
    expect(screen.getByText("ACC doesn't allow the connected account to read RFIs on this project.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Turn off RFIs" })).toBeNull();
  });

  it("a check that can't run says what to do first", async () => {
    const api = apiWith({ post: () => Promise.reject(conflict("not_syncable")) });
    const { container } = show(withChecks({ rfi: null }, OFF), api, { canEditSettings: false });
    fireEvent.click(screen.getByRole("button", { name: "Check ACC access" }));
    expect(await screen.findByText("Connect ACC and pick the ACC project first, then check again.")).toBeTruthy();
    expect(container.textContent).not.toMatch(/not_syncable/);
  });

  it("an older server without checks shows no check line", () => {
    show(OFF, apiWith(), { canEditSettings: false });
    expect(screen.queryByRole("button", { name: "Check ACC access" })).toBeNull();
  });
});

describe("DocumentTypesSection: NYA's company or role", () => {
  it("lists names with their context only, never an id", async () => {
    const api = apiWith();
    const { container } = render(<NyaPartiesPicker api={api} companyKnown={null} onToast={vi.fn()} />);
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
    render(<NyaPartiesPicker api={apiWith({ get: () => Promise.resolve({ ...PARTIES, companyKnown: false }) })} companyKnown={null} onToast={vi.fn()} />);
    expect(
      await screen.findByText(
        "Only submittals assigned to the connected person are matched; add NYA's company or role in setup."
      )
    ).toBeTruthy();
  });

  it("drops that note once the last sync knows NYA's company, or a company is saved", async () => {
    // turning submittals on said unknown; the last sync since knows it
    const { unmount } = render(<NyaPartiesPicker api={apiWith()} companyKnown={false} onToast={vi.fn()} />);
    expect(await screen.findByText("Unnamed company 1")).toBeTruthy();
    expect(screen.queryByText(/Only submittals assigned to the connected person/)).toBeNull();
    unmount();
    // no sync stored an answer yet (null): the enable answer stands
    const first = render(
      <NyaPartiesPicker api={apiWith({ get: () => Promise.resolve({ ...PARTIES, companyKnown: null }) })} companyKnown={false} onToast={vi.fn()} />
    );
    expect(await screen.findByText(/Only submittals assigned to the connected person/)).toBeTruthy();
    first.unmount();
    const options = OPTIONS.map((o) => ({ ...o, kind: "company" }));
    const company = options[0];
    showPicker(apiWith({ get: () => Promise.resolve({ ...PARTIES, options, companyKnown: false, parties: [{ name: company.name, ref: company.ref }] }) }));
    expect(await screen.findByText("Unnamed company 1")).toBeTruthy();
    expect(screen.queryByText(/Only submittals assigned to the connected person/)).toBeNull();
  });

  it("shows the preview counts before saving, then the saved counts", async () => {
    const api = apiWith({
      get: (path) =>
        path.includes("/preview")
          ? Promise.resolve({ marked: 12, unmarked: 0, regrouped: 3, rescoped: 0 })
          : Promise.resolve(PARTIES),
      put: () => Promise.resolve({ version: 5, parties: [], marked: 12, unmarked: 0, regrouped: 3, rescoped: 0 }),
    });
    showPicker(api);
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
    const out = showPicker(api);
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

describe("DocumentTypesSection: NYA review time per document type", () => {
  // RFIs unsaved (the server's default, 7 calendar days); submittals saved in business days
  const TIMES = {
    rfi: { days: 7, unit: "calendar", saved: false },
    submittal: { days: 21, unit: "business", saved: true, reviewBusinessDays: 21 },
  };
  const routed = (put, times = TIMES) =>
    apiWith({
      get: (path) => {
        const m = /^\/settings\/review-days\?kind=(\w+)/.exec(path);
        if (path === "/settings/overdue-by") return Promise.resolve({ overdueBy: "acc", saved: false });
        return m ? Promise.resolve(times[m[1]]) : Promise.resolve(PARTIES);
      },
      put,
    });
  const box = (kind) => screen.findByRole("spinbutton", { name: `NYA review time for ${kind}` });

  it("asks each type separately; an unsaved default says so, a saved value fills the box", async () => {
    const api = routed();
    const onReviewTime = vi.fn();
    show(ON, api, { onReviewTime });
    const rfi = await box("RFIs");
    const sub = await box("submittals");
    expect(api.get).toHaveBeenCalledWith("/settings/review-days?kind=rfi", expect.anything());
    expect(api.get).toHaveBeenCalledWith("/settings/review-days?kind=submittal", expect.anything());
    expect(rfi.value).toBe(""); // the default is in calendar days: the contract's value is typed in
    expect(sub.value).toBe("21");
    expect(
      screen.getByText("Not set yet: using 7 calendar days until you save the contract's review time.")
    ).toBeTruthy();
    expect(screen.getAllByText("business days (Mon-Fri)")).toHaveLength(2);
    // RFIs: Save offered (disabled until a number is typed); submittals: nothing to save
    const saves = screen.getAllByRole("button", { name: "Save review time" });
    expect(saves).toHaveLength(1);
    expect(saves[0].disabled).toBe(true);
    await waitFor(() => expect(onReviewTime).toHaveBeenCalledWith("rfi", { days: 7, unit: "calendar", saved: false }));
    expect(onReviewTime).toHaveBeenCalledWith("submittal", { days: 21, unit: "business", saved: true });
  });

  it("saves the RFI time in business days, reports it and says who it reaches", async () => {
    const api = routed(() => Promise.resolve({ days: 5, unit: "business", saved: true }));
    const onReviewTime = vi.fn();
    const { onToast } = show(ON, api, { onReviewTime });
    fireEvent.change(await box("RFIs"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Save review time" }));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith("/settings/review-days?kind=rfi", { days: 5, unit: "business" }, expect.anything())
    );
    await waitFor(() =>
      expect(onToast).toHaveBeenCalledWith(
        "NYA review time for RFIs saved: 5 business days. Everyone on this project sees the new due dates.",
        "success"
      )
    );
    expect(onReviewTime).toHaveBeenLastCalledWith("rfi", { days: 5, unit: "business", saved: true });
    expect(screen.queryByText(/Not set yet/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Save review time" })).toBeNull();
  });

  it("an unsaved business-day default can be saved as it is (confirming the contract's value)", async () => {
    const api = routed(() => Promise.resolve({ days: 21, unit: "business", saved: true }), {
      ...TIMES,
      submittal: { days: 21, unit: "business", saved: false },
    });
    show(ON, api);
    expect((await box("submittals")).value).toBe("21");
    expect(await screen.findByText("Not set yet: using 21 business days until you save the contract's review time.")).toBeTruthy();
    const saves = screen.getAllByRole("button", { name: "Save review time" });
    fireEvent.click(saves.find((b) => !b.disabled));
    await waitFor(() =>
      expect(api.put).toHaveBeenCalledWith("/settings/review-days?kind=submittal", { days: 21, unit: "business" }, expect.anything())
    );
  });

  it("reads an older server's submittal answer as saved business days", async () => {
    show(ON, routed(undefined, { rfi: TIMES.rfi, submittal: { reviewBusinessDays: 15 } }));
    expect((await box("submittals")).value).toBe("15");
  });

  it("refuses a value outside 1-90 before sending, and says a server refusal in words", async () => {
    const api = routed(() => Promise.reject(Object.assign(new Error("422"), { status: 422, body: { error: "bad_review_days" } })));
    const { container } = show(ON, api);
    const input = await box("submittals");
    fireEvent.change(input, { target: { value: "91" } });
    expect(screen.getByText("Enter a whole number of business days from 1 to 90.")).toBeTruthy();
    const save = () => screen.getAllByRole("button", { name: "Save review time" }).at(-1);
    expect(save().disabled).toBe(true);
    fireEvent.change(input, { target: { value: "30" } });
    fireEvent.click(save());
    expect(await screen.findByText("Enter a whole number of business days from 1 to 90.")).toBeTruthy();
    expect(container.textContent).not.toMatch(/bad_review_days/);
  });

  it("a failed load says so with Try again and reports it", async () => {
    const api = apiWith({
      get: (path) =>
        path.startsWith("/settings/review-days")
          ? Promise.reject(new Error("down"))
          : Promise.resolve(path === "/settings/overdue-by" ? { overdueBy: "acc", saved: false } : PARTIES),
    });
    const onReviewTime = vi.fn();
    show(OFF, api, { onReviewTime });
    expect(await screen.findByText("Couldn't load the NYA review time.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(onReviewTime).toHaveBeenCalledWith("rfi", false);
  });

  it("only for types that are on, and not without edit_settings", () => {
    const api = routed();
    show(OFF, api);
    expect(api.get).not.toHaveBeenCalledWith("/settings/review-days?kind=submittal", expect.anything());
    cleanup();
    const api2 = routed();
    show(ON, api2, { canEditSettings: false });
    expect(screen.queryByText("NYA review time")).toBeNull();
    expect(api2.get).not.toHaveBeenCalled();
  });
});

describe("NyaPartiesPicker: the filter", () => {
  const MANY = [
    ...Array.from({ length: 6 }, (_, i) => ({
      ref: `${i}.v`,
      name: `Unnamed company ${i + 1}`,
      seenWith: i === 2 ? ["Raj Patel"] : [],
      examples: [`0011${i}`],
    })),
    { ref: "6.v", name: "Unnamed role 1", seenWith: [], examples: [] },
    { ref: "7.v", name: "Unnamed person 1", seenWith: ["Jane Doe"], examples: [] },
  ];
  const listed = (container) => [...container.querySelectorAll("input[type=checkbox]")].map((c) => c.closest("label").textContent);

  it("searches, counts, pins a chosen option the filter hides, Esc and Clear reset", async () => {
    const api = apiWith({ get: () => Promise.resolve({ ...PARTIES, options: MANY, parties: [{ name: "Unnamed company 1", ref: "0.v" }] }) });
    const { container } = showPicker(api);
    const box = await screen.findByRole("searchbox", { name: "Filter the companies, roles and people" });
    expect(screen.getByText(/^8 · 1 selected$/)).toBeTruthy();
    // every kind is known here (all unnamed): the kind chips with counts
    expect(screen.getByRole("button", { name: "Roles 1" })).toBeTruthy();
    fireEvent.change(box, { target: { value: "raj  PATEL" } });
    expect(screen.getByText(/^1 of 8/)).toBeTruthy();
    expect(screen.getByText("Selected, outside this filter")).toBeTruthy();
    expect(listed(container)).toHaveLength(2);
    const pinned = screen.getByRole("checkbox", { name: /Unnamed company 1/ });
    expect(pinned.checked).toBe(true);
    fireEvent.keyDown(box, { key: "Escape" });
    expect(box.value).toBe("");
    expect(listed(container)).toHaveLength(8);
    fireEvent.change(box, { target: { value: "zzz" } });
    expect(screen.getByText("Nothing matches “zzz”.")).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: /Clear filter/ })[0]);
    expect(box.value).toBe("");
  });

  it("kind chips and Selected narrow the list; named options come first, kinds unknown = no kind chips", async () => {
    const options = [...MANY.slice(0, 7), { ref: "7.v", name: "Ann Lee", seenWith: [], examples: [] }];
    const api = apiWith({ get: () => Promise.resolve({ ...PARTIES, options }) });
    const { container } = showPicker(api);
    await screen.findByRole("searchbox");
    expect(listed(container)[0]).toBe("Ann Lee");
    expect(screen.queryByRole("button", { name: /^Roles/ })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: /Unnamed role 1/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Selected/ }));
    expect(listed(container)).toEqual(["Unnamed role 1"]);
    fireEvent.click(screen.getByRole("button", { name: /^Selected/ }));
    fireEvent.click(screen.getByRole("button", { name: "Named only" }));
    expect(listed(container)).toEqual(["Unnamed role 1", "Ann Lee"]); // the pinned choice on top
    expect(screen.getByText("Selected, outside this filter")).toBeTruthy();
  });
});

describe("OverdueBy: which due date counts as overdue", () => {
  const overdueApi = (put) =>
    apiWith({
      get: (path) => Promise.resolve(path === "/settings/overdue-by" ? { overdueBy: "acc", saved: false } : { days: 7, unit: "calendar", saved: false }),
      put,
    });
  const ours = () => screen.findByRole("radio", { name: /NYA due \(calculated\)/ });
  const acc = () => screen.findByRole("radio", { name: /^Due \(ACC\)/ });

  it("shows the stored choice and saves another on click", async () => {
    const api = overdueApi(() => Promise.resolve({ overdueBy: "review_time", saved: true }));
    const { onToast } = show(OFF, api);
    expect((await acc()).getAttribute("aria-checked")).toBe("true");
    fireEvent.click(await ours());
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/settings/overdue-by", { overdueBy: "review_time" }, expect.anything()));
    await waitFor(() => expect(onToast).toHaveBeenCalledWith(expect.stringContaining("NYA due (calculated)"), "success"));
    expect((await ours()).getAttribute("aria-checked")).toBe("true");
  });

  it("not offered while RFIs are off (the dashboard and the counts are RFI-only)", async () => {
    const api = overdueApi();
    show({ id: "p", itemKinds: ["submittal"] }, api);
    await screen.findAllByRole("switch");
    expect(screen.queryByRole("radio", { name: /NYA due \(calculated\)/ })).toBeNull();
    expect(api.get).not.toHaveBeenCalledWith("/settings/overdue-by", expect.anything());
  });

  it("a failed save puts the choice back and says so", async () => {
    const api = overdueApi(() => Promise.reject(new Error("down")));
    show(OFF, api);
    fireEvent.click(await ours());
    expect(await screen.findByText("Couldn't save the overdue setting. Try again.")).toBeTruthy();
    expect((await acc()).getAttribute("aria-checked")).toBe("true");
  });
});
