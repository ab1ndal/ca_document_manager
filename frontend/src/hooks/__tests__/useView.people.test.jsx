// @vitest-environment jsdom
// useView and Person labels (people-directory Task 7): a refresh answer's `peopleStamp`, labels
// merged from a PUT answer, and `mergePeople` (a people reload after the stamp moved).
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useView } from "../useView.js";
import { setViewStore } from "@/lib/viewCache";
import { displayInternal } from "@/lib/internalColumns";
import { peopleMap } from "@/lib/people";

const ES = "aaaaaaaaaaa1";
const AZ = "aaaaaaaaaaa2";
const TEAM = { id: "engr", key: "nya:engr", name: "Engr", type: "person" };
const rows = () => ({
  items: [{ id: "r1", customIdentifier: "05221", "nya:engr": [ES], _internal: { "nya:engr": 4 } }],
  review: [],
  rejected: [],
  generatedAt: "t",
  internalStamp: "s1",
  internalPeople: { [ES]: { label: "Eleanor Siow (ES)", initials: "ES", status: "active" } },
});
const flush = () => act(async () => {
  for (let i = 0; i < 6; i++) await Promise.resolve();
});

function stubApi(stamps) {
  let n = 0;
  return {
    get: vi.fn(async () => rows()),
    post: vi.fn(async () => ({ done: true, changed: 0, syncedAt: "s", internalStamp: "s1", peopleStamp: stamps[Math.min(n++, stamps.length - 1)] })),
    put: vi.fn(async (_url, body) => ({
      value: body.value, version: 5, updatedBy: "Me",
      internalPeople: { [ES]: { label: "Eleanor Siow (ES)", initials: "ES", status: "active" }, [AZ]: { label: "Ana Zhou (AZ)", initials: "AZ", status: "active" } },
    })),
  };
}

async function setup(api) {
  const hook = renderHook(() => useView(api, { projectId: "p1", onToast: vi.fn() }));
  act(() => {
    hook.result.current.load("v1", "", ["nya:engr"]);
  });
  await flush();
  return hook;
}
const cell = (result) => displayInternal(TEAM, result.current.data.items[0]["nya:engr"], result.current.data.internalPeople);

describe("useView person labels", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setViewStore(null);
  });
  afterEach(() => {
    vi.useRealTimers();
    setViewStore(undefined);
  });

  it("a PUT answer's labels resolve the new team", async () => {
    const { result } = await setup(stubApi(["p1"]));
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], TEAM, [ES, AZ]);
    });
    expect(cell(result)).toBe("Eleanor Siow (ES); Ana Zhou (AZ)");
  });

  it("labels update after a people stamp change", async () => {
    const api = stubApi(["p1", "p2"]);
    const { result } = await setup(api); // the load's own refresh answers "p1"
    expect(result.current.peopleStamp).toBe("p1");
    await act(async () => {
      await result.current.refresh();
    });
    expect(result.current.peopleStamp).toBe("p2");
    // the page reloads GET /people on the change and merges the list's labels (no row reload)
    const gets = api.get.mock.calls.length;
    act(() => {
      result.current.mergePeople(peopleMap([{ id: ES, kind: "staff", name: "Eleanor Lim", initials: "EL", status: "former" }]));
    });
    expect(cell(result)).toBe("Eleanor Lim (EL) (left NYA)");
    expect(api.get.mock.calls.length).toBe(gets);
  });

  it("allowInactive is sent only when asked", async () => {
    const api = stubApi(["p1"]);
    const { result } = await setup(api);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], TEAM, [AZ]);
    });
    expect("allowInactive" in api.put.mock.calls[0][1]).toBe(false);
    await act(async () => {
      await result.current.setInternal(result.current.data.items[0], TEAM, [ES], { allowInactive: true });
    });
    expect(api.put.mock.calls[1][1].allowInactive).toBe(true);
  });

  it("a person marked inactive meanwhile: the toast names them, no Retry, the people list reloads", async () => {
    const api = stubApi(["p1"]);
    api.put = vi.fn(async () => {
      throw Object.assign(new Error("forbidden"), { status: 403, body: { error: "person_inactive", person: { label: "Ana Zhou (AZ)" } } });
    });
    const onToast = vi.fn();
    const hook = renderHook(() => useView(api, { projectId: "p1", onToast }));
    act(() => {
      hook.result.current.load("v1", "", ["nya:engr"]);
    });
    await flush();
    const onPersonRefused = vi.fn();
    await act(async () => {
      await hook.result.current.setInternal(hook.result.current.data.items[0], TEAM, [AZ], { onPersonRefused });
    });
    expect(onPersonRefused).toHaveBeenCalledTimes(1);
    const said = onToast.mock.calls.find((c) => String(c[0]).includes("Ana Zhou"));
    expect(said[0]).toBe("Ana Zhou (AZ) was marked inactive. Pick someone else, or ask a PM.");
    expect(said[2]?.action).toBeUndefined();
  });
});
