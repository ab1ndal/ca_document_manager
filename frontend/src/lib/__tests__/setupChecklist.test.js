import { describe, it, expect } from "vitest";
import { FIELDS_UNAVAILABLE, READY_STEPS_HINT, checklistSteps, progressText, readyToActivate, showChecklist } from "../setupChecklist.js";

const project = (over = {}) => ({
  id: "p1",
  status: "setup",
  permissions: ["view", "manage_members", "manage_project", "connect"],
  connection: { connected: true, accountName: "Jo Doe", accountEmail: "jo@example.com" },
  platformProject: { name: "Main Hospital" },
  sync: { lastIncrementalSuccessAt: "2026-12-03T18:00:00+00:00", lastFullSuccessAt: null },
  ...over,
});
const pm = { email: "pm@example.com", role: "pm", name: "Pat" };
const staff = { email: "s@example.com", role: "staff" };
const VIEWS = [{ name: "All RFIs" }];
const byKey = (steps) => Object.fromEntries(steps.map((s) => [s.key, s]));

describe("checklistSteps", () => {
  it("ticks every step from the loaded data", () => {
    const steps = checklistSteps({ project: project(), detailReady: true, members: [pm, staff], missingNames: 0, views: VIEWS });
    expect(steps.map((s) => s.key)).toEqual(["connect", "platform", "pm", "sync", "views", "fields"]);
    expect(steps.every((s) => s.state === "done")).toBe(true);
    expect(byKey(steps).fields.optional).toBe(true);
    expect(steps.filter((s) => s.optional)).toHaveLength(1);
  });

  it("needs the account identified, not only connected", () => {
    const p = project({ connection: { connected: true, accountName: null, accountEmail: null } });
    const s = byKey(checklistSteps({ project: p, detailReady: true, members: [pm], missingNames: 0, views: VIEWS }));
    expect(s.connect.state).toBe("todo");
    expect(s.connect.text).toMatch(/reconnect/i);
    const none = byKey(checklistSteps({ project: project({ connection: { connected: false } }), detailReady: true, members: [pm], missingNames: 0 }));
    expect(none.connect.state).toBe("todo");
  });

  it("asks for an ACC project and a PM", () => {
    const s = byKey(checklistSteps({ project: project({ platformProject: null }), detailReady: true, members: [staff], missingNames: 0 }));
    expect(s.platform.state).toBe("todo");
    expect(s.pm.state).toBe("todo");
  });

  it("counts a full sync as the first sync, and no sync as not done", () => {
    const full = project({ sync: { lastIncrementalSuccessAt: null, lastFullSuccessAt: "2026-12-02T09:00:00+00:00" } });
    expect(byKey(checklistSteps({ project: full, detailReady: true, members: [pm], missingNames: 0, views: VIEWS })).sync.state).toBe("done");
    const never = project({ sync: { lastIncrementalSuccessAt: null, lastFullSuccessAt: null } });
    expect(byKey(checklistSteps({ project: never, detailReady: true, members: [pm], missingNames: 0, views: VIEWS })).sync.state).toBe("todo");
  });

  it("reports unnamed fields as an optional open step", () => {
    const s = byKey(checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 3, views: VIEWS }));
    expect(s.fields.state).toBe("todo");
    expect(s.fields.text).toContain("3 fields");
  });

  it("says what is still loading and what could not be checked", () => {
    const loading = byKey(checklistSteps({ project: project(), detailReady: false, members: null, missingNames: undefined, views: null }));
    expect(["connect", "platform", "pm", "sync", "views", "fields"].map((k) => loading[k].state)).toEqual(Array(6).fill("checking"));
    const failed = byKey(checklistSteps({ project: project(), detailReady: true, members: false, missingNames: null, views: VIEWS }));
    expect(failed.pm.state).toBe("unknown");
    expect(failed.fields.state).toBe("unknown");
  });

  it("leaves out the optional fields step when the server has no fields list yet", () => {
    const steps = checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: FIELDS_UNAVAILABLE, views: VIEWS });
    expect(steps.map((s) => s.key)).toEqual(["connect", "platform", "pm", "sync", "views"]);
    expect(readyToActivate(steps)).toBe(true);
    expect(progressText(steps)).toBe("5 of 5 done");
  });

  it("links each open step to its section", () => {
    const steps = checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 0, views: VIEWS });
    expect(steps.map((s) => s.target)).toEqual(["connection", "acc-project", "people", "connection", "views", "fields"]);
  });

  it("never shows an id", () => {
    const p = project({ connection: { connected: true, accountName: null, accountEmail: "jo@example.com" } });
    const text = JSON.stringify(checklistSteps({ project: p, detailReady: true, members: [pm], missingNames: 1, views: VIEWS }).map((s) => [s.title, s.text]));
    expect(text).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/i);
  });
});

describe("readyToActivate", () => {
  it("needs steps 1-5 done; the optional step never blocks", () => {
    const done = checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 4, views: VIEWS });
    expect(readyToActivate(done)).toBe(true);
    const noPm = checklistSteps({ project: project(), detailReady: true, members: [staff], missingNames: 0, views: VIEWS });
    expect(readyToActivate(noPm)).toBe(false);
    const loading = checklistSteps({ project: project(), detailReady: true, members: null, missingNames: 0, views: VIEWS });
    expect(readyToActivate(loading)).toBe(false);
    expect(READY_STEPS_HINT).toMatch(/^Finish steps 1.5 first.?$/);
  });
});

describe("showChecklist", () => {
  it("shows only while setting up, to those who can manage the project", () => {
    expect(showChecklist(project())).toBe(true);
    expect(showChecklist(project({ status: "active" }))).toBe(false);
    expect(showChecklist(project({ status: "archived" }))).toBe(false);
    expect(showChecklist(project({ permissions: ["view", "manage_members"] }))).toBe(false);
  });
});

describe("checklistSteps: Create the views", () => {
  const steps = (views) => byKey(checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 0, views }));
  it("adds Create the views (todo/done/unknown/checking)", () => {
    expect(steps([]).views).toMatchObject({ state: "todo", title: "Create the views", target: "views", optional: false, text: "Pick a starting set of views for the RFI list." });
    expect(steps([{ name: "INC 1" }, { name: "INC 2" }, { name: "All RFIs" }]).views).toMatchObject({ state: "done", text: "3 views: INC 1, INC 2…" });
    expect(steps([{ name: "All RFIs" }]).views.text).toBe("1 view: All RFIs");
    expect(steps(false).views).toMatchObject({ state: "unknown", text: "Couldn't check — the views didn't load." });
    expect(steps(null).views.state).toBe("checking");
  });

  it("readyToActivate needs views", () => {
    const all = (views) => checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 0, views });
    expect(readyToActivate(all([]))).toBe(false);
    expect(readyToActivate(all(false))).toBe(false);
    expect(readyToActivate(all(VIEWS))).toBe(true);
  });

  it("progressText counts 5 required", () => {
    const s = checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 2, views: [] });
    expect(progressText(s)).toBe("4 of 5 done");
  });
});
