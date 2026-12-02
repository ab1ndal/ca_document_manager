import { describe, it, expect, afterEach, vi } from "vitest";
import {
  FILTER_THRESHOLD,
  LINK_UNAVAILABLE_NOTICE,
  afterRecheck,
  startNotice,
  describeProject,
  filterEntries,
  markFreshSignIn,
  pickerEntries,
  pickerHeading,
  pickerSummary,
  startProjectId,
  switcherActions,
  takeFreshSignIn,
} from "../projectPicker.js";

const P = (id, extra = {}) => ({ id, name: `Name ${id}`, status: "active", role: "staff", ...extra });

describe("startProjectId", () => {
  const projects = [P("a"), P("b"), P("c")];

  it("opens a visible URL project directly, even right after sign-in", () => {
    expect(startProjectId(projects, { urlId: "b", storedId: "c", freshSignIn: true })).toBe("b");
    expect(startProjectId(projects, { urlId: "b", storedId: "c" })).toBe("b");
  });
  it("shows the picker after a fresh sign-in", () => {
    expect(startProjectId(projects, { storedId: "c", freshSignIn: true })).toBeNull();
    expect(startProjectId(projects, { urlId: "hidden", storedId: "c", freshSignIn: true })).toBeNull();
  });
  it("shows the picker after a fresh sign-in even with one project", () => {
    expect(startProjectId([P("only")], { freshSignIn: true })).toBeNull();
  });
  it("reopens like before when the session already existed", () => {
    expect(startProjectId(projects, { storedId: "c" })).toBe("c");
    expect(startProjectId(projects, { urlId: "hidden", storedId: "gone" })).toBe("a");
    expect(startProjectId([P("s", { status: "setup" }), P("act")], {})).toBe("act");
    expect(startProjectId([P("only")])).toBe("only");
  });
  it("is null (the picker's empty state) without projects", () => {
    expect(startProjectId([], { storedId: "a" })).toBeNull();
    expect(startProjectId(null)).toBeNull();
  });
});

describe("startNotice", () => {
  const projects = [P("a"), P("b")];

  it("says a linked project is unavailable when the picker opens instead", () => {
    expect(startNotice(projects, { urlId: "hidden", freshSignIn: true })).toBe(LINK_UNAVAILABLE_NOTICE);
    expect(startNotice([], { urlId: "hidden" })).toBe(LINK_UNAVAILABLE_NOTICE);
  });
  it("never names the project", () => {
    expect(LINK_UNAVAILABLE_NOTICE.message).toBe("That project isn't available to your account.");
    expect(startNotice(projects, { urlId: "secret-id", freshSignIn: true }).message).not.toContain("secret-id");
  });
  it("is silent when the link opens, when there was no link, or when another project opens", () => {
    expect(startNotice(projects, { urlId: "a", freshSignIn: true })).toBeNull();
    expect(startNotice(projects, { freshSignIn: true })).toBeNull();
    expect(startNotice(projects, { urlId: "hidden", storedId: "b" })).toBeNull();
  });
});

describe("afterRecheck", () => {
  const list = [P("a"), P("b")];

  it("keeps the picker in place when no project is selected", () => {
    expect(afterRecheck(list, null)).toEqual({ projectId: null, gone: false });
    expect(afterRecheck([], null)).toEqual({ projectId: null, gone: false });
  });
  it("keeps a still-visible project and moves off a gone one", () => {
    expect(afterRecheck(list, "b")).toEqual({ projectId: "b", gone: false });
    expect(afterRecheck(list, "x")).toEqual({ projectId: "a", gone: true });
  });
});

describe("fresh sign-in flag", () => {
  afterEach(() => vi.unstubAllGlobals());

  const memoryStorage = () => {
    const data = new Map();
    return {
      getItem: (k) => (data.has(k) ? data.get(k) : null),
      setItem: (k, v) => data.set(k, String(v)),
      removeItem: (k) => data.delete(k),
    };
  };

  it("is taken once", () => {
    vi.stubGlobal("sessionStorage", memoryStorage());
    expect(takeFreshSignIn()).toBe(false);
    markFreshSignIn();
    expect(takeFreshSignIn()).toBe(true);
    expect(takeFreshSignIn()).toBe(false);
  });
  it("reads as not fresh when storage is blocked", () => {
    const boom = () => {
      throw new Error("blocked");
    };
    vi.stubGlobal("sessionStorage", { getItem: boom, setItem: boom, removeItem: boom });
    expect(() => markFreshSignIn()).not.toThrow();
    expect(takeFreshSignIn()).toBe(false);
  });
});

describe("describeProject", () => {
  it("names the status and the user's role, never the id", () => {
    const d = describeProject(P("tower-a", { name: "Tower A", role: "pm" }));
    expect(d).toMatchObject({ name: "Tower A", status: "Active", role: "PM", archived: false, lastOpened: false });
    const visible = [d.name, d.status, d.role].join(" ");
    expect(visible).not.toContain("tower-a");
  });
  it("labels firm roles and the other statuses", () => {
    expect(describeProject(P("x", { role: "admin", status: "setup" }))).toMatchObject({
      role: "Admin",
      status: "Setting up",
      tone: "setup",
    });
    expect(describeProject(P("x", { role: "principal", status: "archived" }))).toMatchObject({
      role: "Principal",
      status: "Archived",
      archived: true,
    });
  });
  it("shows nothing for unknown codes and a neutral name when unnamed", () => {
    const d = describeProject({ id: "9f1c", name: "  ", status: "weird", role: "owner" });
    expect(d).toMatchObject({ name: "Untitled project", status: null, role: null, tone: "unknown" });
  });
  it("marks the last opened project", () => {
    expect(describeProject(P("a"), "a").lastOpened).toBe(true);
    expect(describeProject(P("a"), "b").lastOpened).toBe(false);
    expect(describeProject(P("a"), null).lastOpened).toBe(false);
  });
});

describe("pickerEntries", () => {
  it("lists active, then setting up, then archived, each by name", () => {
    const list = [
      P("1", { name: "Zeta", status: "archived" }),
      P("2", { name: "beta" }),
      P("3", { name: "Gamma", status: "setup" }),
      P("4", { name: "Alpha" }),
      P("5", { name: "Building 10" }),
      P("6", { name: "Building 9" }),
    ];
    expect(pickerEntries(list).map((e) => e.name)).toEqual([
      "Alpha",
      "beta",
      "Building 9",
      "Building 10",
      "Gamma",
      "Zeta",
    ]);
  });
  it("is empty for a missing list", () => {
    expect(pickerEntries(null)).toEqual([]);
  });
});

describe("filterEntries", () => {
  const entries = pickerEntries([P("1", { name: "Kaiser San Jose" }), P("2", { name: "LAX Terminal 5" })]);

  it("matches every word, case-insensitive", () => {
    expect(filterEntries(entries, "san KAISER").map((e) => e.name)).toEqual(["Kaiser San Jose"]);
    expect(filterEntries(entries, "terminal 9")).toEqual([]);
  });
  it("returns everything for a blank query", () => {
    expect(filterEntries(entries, "   ")).toBe(entries);
    expect(filterEntries(entries, undefined)).toBe(entries);
  });
  it("has a threshold above a handful of projects", () => {
    expect(FILTER_THRESHOLD).toBeGreaterThanOrEqual(5);
  });
});

describe("pickerHeading", () => {
  it("asks to choose only when there is something to choose", () => {
    expect(pickerHeading([{}])).toBe("Choose a project");
    expect(pickerHeading([])).toBe("No projects yet");
  });
});

describe("pickerSummary", () => {
  it("explains an empty list for members and for Admins", () => {
    expect(pickerSummary([])).toMatch(/aren't on any projects/);
    expect(pickerSummary([], { canCreate: true })).toMatch(/Create the first one/);
  });
  it("counts projects", () => {
    expect(pickerSummary([{}])).toBe("You have access to one project.");
    expect(pickerSummary([{}, {}, {}])).toBe("You have access to 3 projects.");
  });
});

describe("switcherActions", () => {
  it("lists the allowed actions in a fixed order", () => {
    expect(switcherActions({ canShowAll: true, canOpenSetup: true, canCreate: true })).toEqual(["all", "setup", "new"]);
    expect(switcherActions({ canShowAll: true })).toEqual(["all"]);
    expect(switcherActions({ canCreate: true })).toEqual(["new"]);
    expect(switcherActions()).toEqual([]);
  });
});
