import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { ApiError, ForbiddenError, NotFoundError, TimeoutError } from "../api.js";
import {
  can,
  isProjectGoneError,
  pickProjectId,
  reconcileProject,
  readLastProject,
  readLocation,
  saveLastProject,
  writeLocation,
} from "../projects.js";

const P = (id, permissions = ["view"]) => ({ id, name: `Name ${id}`, status: "active", permissions });

describe("pickProjectId", () => {
  const projects = [P("a"), P("b"), P("c")];

  it("uses the URL project when it is visible", () => {
    expect(pickProjectId(projects, "b", "c")).toBe("b");
  });
  it("falls back to the stored project when the URL one is not visible", () => {
    expect(pickProjectId(projects, "hidden", "c")).toBe("c");
    expect(pickProjectId(projects, null, "c")).toBe("c");
  });
  it("falls back to the first project when neither is visible", () => {
    expect(pickProjectId(projects, "x", "y")).toBe("a");
    expect(pickProjectId(projects, null, null)).toBe("a");
  });
  it("is null without projects", () => {
    expect(pickProjectId([], "a", "a")).toBeNull();
    expect(pickProjectId(null, "a", "a")).toBeNull();
  });
  it("prefers the first active project over setup/archived ones in the fallback", () => {
    const mixed = [
      { ...P("s"), status: "setup" },
      { ...P("z"), status: "archived" },
      { ...P("act"), status: "active" },
    ];
    expect(pickProjectId(mixed, null, null)).toBe("act");
    expect(pickProjectId(mixed, "gone", "gone")).toBe("act");
  });
  it("still honours an explicit URL or stored choice of a setup project", () => {
    const mixed = [{ ...P("s"), status: "setup" }, P("act")];
    expect(pickProjectId(mixed, "s", null)).toBe("s");
    expect(pickProjectId(mixed, null, "s")).toBe("s");
  });
  it("falls back to the first project when none is active", () => {
    const none = [{ ...P("s"), status: "setup" }, { ...P("z"), status: "archived" }];
    expect(pickProjectId(none, null, null)).toBe("s");
  });
});

describe("isProjectGoneError", () => {
  it("is true for 404 and 403 (project removed, archived or access revoked)", () => {
    expect(isProjectGoneError(new NotFoundError({}))).toBe(true);
    expect(isProjectGoneError(new ForbiddenError({}))).toBe(true);
  });
  it("is false for network, timeout and server errors", () => {
    expect(isProjectGoneError(new ApiError(0, null))).toBe(false);
    expect(isProjectGoneError(new TimeoutError(8000))).toBe(false);
    expect(isProjectGoneError(new ApiError(503, {}))).toBe(false);
    expect(isProjectGoneError(null)).toBe(false);
  });
});

describe("reconcileProject", () => {
  const list = [P("a"), { ...P("s"), status: "setup" }, P("b")];
  it("keeps a project that is still visible", () => {
    expect(reconcileProject(list, "b")).toEqual({ projectId: "b", gone: false });
  });
  it("moves to another project (active first) when the current one is gone", () => {
    expect(reconcileProject([{ ...P("s"), status: "setup" }, P("b")], "a")).toEqual({ projectId: "b", gone: true });
  });
  it("is null when no project is left", () => {
    expect(reconcileProject([], "a")).toEqual({ projectId: null, gone: true });
  });
});

describe("can", () => {
  it("reads the project's permissions", () => {
    const p = P("a", ["view", "export", "decide"]);
    expect(can(p, "decide")).toBe(true);
    expect(can(p, "connect")).toBe(false);
  });
  it("is false without a project or permissions", () => {
    expect(can(null, "view")).toBe(false);
    expect(can({ id: "a" }, "view")).toBe(false);
  });
});

describe("location", () => {
  let replaceState;
  const setUrl = (search) => {
    vi.stubGlobal("window", {
      location: { href: `https://app.example/${search}`, pathname: "/", search, hash: "" },
      history: { replaceState },
    });
  };
  beforeEach(() => {
    replaceState = vi.fn();
  });
  afterEach(() => vi.unstubAllGlobals());

  it("reads project and page from the query string", () => {
    setUrl("?project=p-1&page=setup");
    expect(readLocation()).toEqual({ projectId: "p-1", page: "setup" });
    setUrl("");
    expect(readLocation()).toEqual({ projectId: null, page: null });
  });

  it("writes with replaceState, keeping other params and dropping an empty page", () => {
    setUrl("?project=old&page=setup&x=1");
    writeLocation({ projectId: "new one", page: null });
    const url = replaceState.mock.calls[0][2];
    const params = new URLSearchParams(url.split("?")[1]);
    expect(params.get("project")).toBe("new one");
    expect(params.has("page")).toBe(false);
    expect(params.get("x")).toBe("1");
  });
});

describe("last project", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("round-trips under cadm:lastProject", () => {
    const m = new Map();
    vi.stubGlobal("localStorage", {
      getItem: (k) => (m.has(k) ? m.get(k) : null),
      setItem: (k, v) => m.set(k, v),
    });
    expect(readLastProject()).toBeNull();
    saveLastProject("p-1");
    expect(m.get("cadm:lastProject")).toBe("p-1");
    expect(readLastProject()).toBe("p-1");
  });

  it("never throws when storage fails", () => {
    const boom = () => { throw new Error("blocked"); };
    vi.stubGlobal("localStorage", { getItem: boom, setItem: boom });
    expect(readLastProject()).toBeNull();
    expect(() => saveLastProject("p")).not.toThrow();
  });
});

describe("left company (people-directory R2.7)", () => {
  it("names the refusal of a person marked Left NYA, nothing else", async () => {
    const { isLeftCompany, LEFT_COMPANY_TEXT } = await import("../projects.js");
    expect(isLeftCompany({ status: 403, body: { error: "left_company" } })).toBe(true);
    expect(isLeftCompany({ status: 403, body: { error: "forbidden" } })).toBe(false);
    expect(isLeftCompany({ status: 404, body: { error: "left_company" } })).toBe(false);
    expect(LEFT_COMPANY_TEXT).toBe("Your NYA account no longer has access to this app. Ask an Admin if this is wrong.");
  });
});
