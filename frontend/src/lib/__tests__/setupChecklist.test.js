import { describe, it, expect } from "vitest";
import {
  FIELDS_UNAVAILABLE,
  IMPORTS_UNAVAILABLE,
  checklistSteps,
  currentStep,
  progress,
  progressText,
  readyHint,
  readyToActivate,
  showChecklist,
} from "../setupChecklist.js";

const project = (over = {}) => ({
  id: "p1",
  status: "setup",
  source: "acc",
  itemKinds: ["rfi"],
  permissions: ["view", "manage_members", "manage_project", "connect"],
  connection: { connected: true, accountName: "Jo Doe", accountEmail: "jo@example.com" },
  platformProject: { name: "Main Hospital" },
  sync: { lastIncrementalSuccessAt: "2026-12-03T18:00:00+00:00", lastFullSuccessAt: null },
  ...over,
});
const pm = { email: "pm@example.com", role: "pm", name: "Pat" };
const staff = { email: "s@example.com", role: "staff" };
const VIEWS = { rfi: [{ name: "All RFIs" }] };
const OK = { rfi: { ok: true }, submittal: { ok: true } };
const TIMES = { rfi: { days: 5, unit: "business", saved: true }, submittal: { days: 10, unit: "business", saved: true } };
const IMPORTS = { rfi: true, submittal: true };
const byKey = (steps) => Object.fromEntries(steps.map((s) => [s.key, s]));
const all = (over = {}) =>
  checklistSteps({ project: project(), detailReady: true, members: [pm, staff], missingNames: 0, views: VIEWS, checks: OK, reviewTimes: TIMES, imports: IMPORTS, ...over });
const KEYS = ["connect", "platform", "types", "pm", "review", "sync", "views", "imports", "fields"];

describe("checklistSteps (ACC source, RFIs only)", () => {
  it("ticks every step from the loaded data, in order, the last two optional", () => {
    const steps = all();
    expect(steps.map((s) => s.key)).toEqual(KEYS);
    expect(steps.every((s) => s.state === "done")).toBe(true);
    expect(steps.filter((s) => s.optional).map((s) => s.key)).toEqual(["imports", "fields"]);
    expect(progressText(steps)).toBe("7 of 7 done");
    expect(readyToActivate(steps)).toBe(true);
  });

  it("needs the account identified, not only connected", () => {
    const p = project({ connection: { connected: true, accountName: null, accountEmail: null } });
    expect(byKey(all({ project: p })).connect).toMatchObject({ state: "todo", text: expect.stringMatching(/reconnect/i) });
    expect(byKey(all({ project: project({ connection: { connected: false } }) })).connect.state).toBe("todo");
  });

  it("asks for an ACC project and a PM", () => {
    const s = byKey(all({ project: project({ platformProject: null }), members: [staff] }));
    expect(s.platform.state).toBe("todo");
    expect(s.pm.state).toBe("todo");
  });

  it("counts a full sync as the first sync, and no sync as not done", () => {
    const full = project({ sync: { lastIncrementalSuccessAt: null, lastFullSuccessAt: "2026-12-02T09:00:00+00:00" } });
    expect(byKey(all({ project: full })).sync.state).toBe("done");
    const never = project({ sync: { lastIncrementalSuccessAt: null, lastFullSuccessAt: null } });
    expect(byKey(all({ project: never })).sync).toMatchObject({ state: "todo", text: "Not synced yet." });
  });

  it("reports unnamed fields as an optional open step that never blocks", () => {
    const steps = all({ missingNames: 3 });
    expect(byKey(steps).fields).toMatchObject({ state: "todo", optional: true });
    expect(byKey(steps).fields.text).toContain("3 fields");
    expect(readyToActivate(steps)).toBe(true);
  });

  it("says what is still loading and what could not be checked", () => {
    const loading = byKey(checklistSteps({ project: project(), detailReady: false, members: null, missingNames: undefined, views: null }));
    expect(KEYS.map((k) => loading[k].state)).toEqual(Array(KEYS.length).fill("checking"));
    const failed = byKey(all({ members: false, missingNames: null, views: { rfi: false } }));
    expect(failed.pm.state).toBe("unknown");
    expect(failed.fields.state).toBe("unknown");
    expect(failed.views.state).toBe("unknown");
  });

  it("reads checking, never done, for what the server doesn't answer yet (an older server)", () => {
    const steps = checklistSteps({ project: project(), detailReady: true, members: [pm], missingNames: 0, views: VIEWS });
    const s = byKey(steps);
    expect([s.types.state, s.review.state, s.imports.state]).toEqual(["checking", "checking", "checking"]);
    expect(readyToActivate(steps)).toBe(false);
  });

  it("leaves out the optional fields step when the server has no fields list yet", () => {
    const steps = all({ missingNames: FIELDS_UNAVAILABLE });
    expect(steps.map((s) => s.key)).toEqual(KEYS.slice(0, -1));
    expect(readyToActivate(steps)).toBe(true);
  });

  it("links each step to its section", () => {
    expect(all().map((s) => s.target)).toEqual([
      "connection",
      "acc-project",
      "document-types",
      "people",
      "document-types",
      "connection",
      "views",
      "fields",
      "fields",
    ]);
  });

  it("says a refused ACC check and an unsaved review time in words", () => {
    const s = byKey(all({ checks: { rfi: { ok: false, code: "forbidden" } }, reviewTimes: { rfi: { days: 7, unit: "calendar", saved: false } } }));
    expect(s.types).toMatchObject({ state: "todo", text: "The connected account can't read RFIs." });
    expect(s.review).toMatchObject({ state: "todo", title: "NYA review time", text: "Not set yet (using 7 calendar days)." });
    expect(JSON.stringify(s.types)).not.toContain("forbidden");
  });

  it("never shows an id", () => {
    const p = project({ connection: { connected: true, accountName: null, accountEmail: "jo@example.com" } });
    const text = JSON.stringify(all({ project: p, missingNames: 1 }).map((s) => [s.title, s.text]));
    expect(text).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/i);
  });
});

describe("checklistSteps: Create the views", () => {
  const steps = (rfi) => byKey(all({ views: { rfi } }));
  it("todo / done / unknown / checking", () => {
    expect(steps([]).views).toMatchObject({ state: "todo", title: "Create the views", target: "views", optional: false, text: "Pick a starting set of views for the RFI list." });
    expect(steps([{ name: "INC 1" }, { name: "INC 2" }, { name: "All RFIs" }]).views).toMatchObject({ state: "done", text: "3 views: INC 1, INC 2…" });
    expect(steps([{ name: "All RFIs" }]).views.text).toBe("1 view: All RFIs.");
    expect(steps(false).views.state).toBe("unknown");
    expect(steps(null).views.state).toBe("checking");
  });

  it("readyToActivate needs views", () => {
    expect(readyToActivate(all({ views: { rfi: [] } }))).toBe(false);
    expect(readyToActivate(all({ views: { rfi: false } }))).toBe(false);
    expect(progressText(all({ views: { rfi: [] } }))).toBe("6 of 7 done");
  });
});

describe("checklistSteps: both document types", () => {
  const both = project({
    itemKinds: ["rfi", "submittal"],
    kinds: { submittal: { detailCompleteAt: "2026-12-04T10:00:00+00:00", running: false, firstReadRunning: false } },
  });
  const VIEWS2 = { rfi: [{ name: "All RFIs" }], submittal: [{ name: "All submittals" }] };

  it("one line per type, done only when each type is", () => {
    const steps = all({ project: both, views: VIEWS2 });
    expect(steps.every((s) => s.state === "done")).toBe(true);
    const s = byKey(steps);
    expect(s.review.title).toBe("NYA review times");
    expect(s.review.text).toBe("RFIs: 5 business days\nSubmittals: 10 business days");
    expect(s.views.text).toBe("RFIs: 1 view: All RFIs\nSubmittals: 1 view: All submittals");
    expect(s.imports.title).toBe("Import the ACC exports");
  });

  it("a type still being read keeps the first sync open", () => {
    const reading = project({ itemKinds: ["rfi", "submittal"], kinds: { submittal: { detailCompleteAt: null, firstReadRunning: true } } });
    const s = byKey(all({ project: reading, views: VIEWS2 }));
    expect(s.sync.state).toBe("todo");
    expect(s.sync.text).toMatch(/^RFIs: last synced .*\nSubmittals: reading now…$/);
  });

  it("a type the server says nothing about yet reads checking", () => {
    const s = byKey(all({ project: project({ itemKinds: ["rfi", "submittal"] }), views: { rfi: VIEWS2.rfi } }));
    expect(s.sync.state).toBe("checking");
    expect(s.views.state).toBe("checking");
  });

  it("a refused check on one type: todo, saying which", () => {
    const s = byKey(all({ project: both, views: VIEWS2, checks: { rfi: { ok: true }, submittal: { ok: false } } }));
    expect(s.types.state).toBe("todo");
    expect(s.types.text).toBe("RFIs: can be read\nSubmittals: the connected account can't read submittals");
  });

  it("follows the given kinds (a type turned off drops its parts)", () => {
    const s = byKey(all({ project: both, kinds: ["submittal"], views: VIEWS2 }));
    expect(s.views.text).toBe("1 view: All submittals.");
    expect(s.review.text).toBe("10 business days.");
  });
});

describe("checklistSteps: source", () => {
  it("an unknown source shows no source steps", () => {
    const steps = all({ project: project({ source: "procore" }) });
    expect(steps.map((s) => s.key)).toEqual(KEYS.slice(2));
  });

  it("an older server (no source, no connector) counts as ACC", () => {
    const p = project();
    delete p.source;
    expect(all({ project: p })[0].key).toBe("connect");
    expect(all({ project: { ...p, connector: "acc" } })[0].key).toBe("connect");
  });
});

describe("progress, hint and current step", () => {
  it("counts required steps and names the first open one", () => {
    const steps = all({ members: [staff], views: { rfi: [] } });
    expect(progress(steps)).toEqual({ done: 5, total: 7 });
    expect(currentStep(steps).key).toBe("pm");
    expect(readyHint(steps)).toBe("Finish steps 1–7 first.");
    expect(currentStep(all())).toBeNull();
  });
});

describe("checklistSteps: the page's checks and review times (setup flow Task 7)", () => {
  const both = project({ itemKinds: ["rfi", "submittal"], kinds: { submittal: { detailCompleteAt: "2026-12-08T10:00:00Z" } } });
  const VIEWS2 = { rfi: [{ name: "All RFIs" }], submittal: [{ name: "All submittals" }] };

  it("a check never run is to do, not checking", () => {
    const steps = all({ checks: { rfi: null } });
    expect(byKey(steps).types).toMatchObject({ state: "todo", text: "ACC access not checked yet." });
    expect(currentStep(steps).key).toBe("types");
  });

  it("a review time that failed to load can't be checked", () => {
    expect(byKey(all({ reviewTimes: { rfi: false } })).review.state).toBe("unknown");
  });

  it("without import data the optional step is left out and never blocks activation", () => {
    const steps = all({ imports: IMPORTS_UNAVAILABLE, project: both, views: VIEWS2 });
    expect(steps.map((s) => s.key)).not.toContain("imports");
    expect(readyToActivate(steps)).toBe(true);
    expect(progressText(steps)).toBe("7 of 7 done");
  });

  it("activation waits for every enabled type's check and saved review time", () => {
    const base = { imports: IMPORTS_UNAVAILABLE, project: both, views: VIEWS2 };
    expect(readyToActivate(all({ ...base, checks: { rfi: { ok: true }, submittal: null } }))).toBe(false);
    const unsaved = { ...TIMES, submittal: { days: 21, unit: "business", saved: false } };
    const steps = all({ ...base, reviewTimes: unsaved });
    expect(byKey(steps).review.text).toBe("RFIs: 5 business days\nSubmittals: not set yet (using 21 business days)");
    expect(readyToActivate(steps)).toBe(false);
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
