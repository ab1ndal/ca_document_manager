// @vitest-environment jsdom
// usePeople: GET /people once per project, in memory; old API (404 without an app error code)
// falls back to the members list for managers; any other failure is an error with Retry.
import { describe, it, expect, vi } from "vitest";
import { renderHook, waitFor, act } from "@testing-library/react";
import { usePeople, memberAsPerson } from "../usePeople.js";
import { ApiError, NotFoundError } from "@/lib/api";

const PERSON = { id: "aaaaaaaaaaa1", kind: "staff", name: "Eleanor Siow", initials: "ES", status: "active" };
const MEMBER = { email: "es@nya.com", name: "Eleanor Siow", initials: "ES", role: "pm", status: "Active" };

function makeApi(answers) {
  return {
    get: vi.fn(async (path) => {
      const a = answers[path];
      if (a instanceof Error) throw a;
      if (typeof a === "function") return a();
      return a;
    }),
  };
}

describe("usePeople", () => {
  it("reads the project's people once", async () => {
    const api = makeApi({ "/people": { people: [PERSON], canSeeInactive: true, canManage: true } });
    const { result } = renderHook(() => usePeople(api, { canManage: true }));
    await waitFor(() => expect(result.current.people).toEqual([PERSON]));
    expect(result.current).toMatchObject({ canSeeInactive: true, oldServer: false, error: null });
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(window.localStorage.length).toBe(0); // personal data: memory only
  });

  it("old API (404 on /people) still lists members for a manager", async () => {
    const api = makeApi({ "/people": new NotFoundError({ detail: "Not Found" }), "/members": { members: [MEMBER] } });
    const { result } = renderHook(() => usePeople(api, { canManage: true }));
    await waitFor(() => expect(result.current.oldServer).toBe(true));
    expect(result.current.error).toBeNull();
    expect(result.current.people).toEqual([memberAsPerson(MEMBER)]);
    expect(result.current.people[0]).toMatchObject({ kind: "member", status: "active", signIn: "signed_in", name: "Eleanor Siow" });
  });

  it("old API for Staff: an empty list, no error", async () => {
    const api = makeApi({ "/people": new NotFoundError({ detail: "Not Found" }) });
    const { result } = renderHook(() => usePeople(api, { canManage: false }));
    await waitFor(() => expect(result.current.oldServer).toBe(true));
    expect(result.current.people).toEqual([]);
    expect(result.current.error).toBeNull();
    expect(api.get).toHaveBeenCalledTimes(1); // never /members
  });

  it("an app 404 (unknown project) is an error, not an old API", async () => {
    const api = makeApi({ "/people": new NotFoundError({ error: "not_found" }) });
    const { result } = renderHook(() => usePeople(api, { canManage: true }));
    await waitFor(() => expect(result.current.error).toBeTruthy());
    expect(result.current.oldServer).toBe(false);
  });

  it("a 500 on /people is an error with retry; a later success clears it and oldServer", async () => {
    let fail = true;
    const api = makeApi({
      "/people": () => {
        if (fail) throw new ApiError(500, null);
        return { people: [PERSON], canSeeInactive: false, canManage: false };
      },
    });
    const { result } = renderHook(() => usePeople(api, {}));
    await waitFor(() => expect(result.current.error).toBeInstanceOf(ApiError));
    expect(result.current.oldServer).toBe(false);
    fail = false;
    await act(async () => {
      await result.current.reload();
    });
    expect(result.current.error).toBeNull();
    expect(result.current.people).toEqual([PERSON]);
  });

  it("no api (no project): nothing read", () => {
    const { result } = renderHook(() => usePeople(null, {}));
    expect(result.current.people).toBeNull();
  });
});
