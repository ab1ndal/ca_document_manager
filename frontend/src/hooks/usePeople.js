// The project's people (GET /people), for pickers, the setup page and Person labels. Kept in
// memory only, never in localStorage (names of people are personal data); read once per project
// and again on `reload()` (after a change, or when a refresh answer's people stamp moved).
//
// Deploy skew: the SWA frontend usually lands before the API. A 404 from a server without the
// route is "old API", never an error: a caller with manage_members gets the members list
// (GET /members) in directory shape, everyone else an empty list; `oldServer` says so. Any other
// failure is `error` (the caller offers Retry). A later successful read clears `oldServer`.
import { useCallback, useEffect, useRef, useState } from "react";
import { isMissingRoute, listPeople } from "@/lib/api";

const TIMEOUT_MS = 8000;

/** A member of GET /members as a directory person (old API): no person actions, never an id shown. */
export function memberAsPerson(m) {
  return {
    id: `member:${String(m?.email ?? "").toLowerCase()}`,
    kind: "member",
    name: m?.name || "",
    initials: m?.initials || "",
    company: null,
    email: m?.email || "",
    role: m?.role ?? null,
    status: "active",
    signIn: m?.status === "Active" ? "signed_in" : "invited",
    addedAt: m?.addedAt ?? null,
    addedBy: m?.addedBy ?? null,
    version: null,
  };
}

const EMPTY = { people: null, canSeeInactive: false, canManage: false, error: null, oldServer: false };

/**
 * `api` = the project-relative api (null: no project). `canManage` = the caller has
 * manage_members (decides the old-API fallback). -> {people (null while the first read runs),
 * canSeeInactive, canManage, loading, error, oldServer, reload}.
 */
export function usePeople(api, { canManage = false } = {}) {
  const [state, setState] = useState(EMPTY);
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);
  const manageRef = useRef(canManage);
  useEffect(() => {
    manageRef.current = canManage;
  }, [canManage]);

  const reload = useCallback(async () => {
    if (!api) return null;
    const mine = ++seq.current;
    setLoading(true);
    let next;
    try {
      const res = await listPeople(api, { timeoutMs: TIMEOUT_MS });
      next = {
        people: Array.isArray(res?.people) ? res.people : [],
        canSeeInactive: !!res?.canSeeInactive,
        canManage: !!res?.canManage,
        error: null,
        oldServer: false,
      };
    } catch (e) {
      if (isMissingRoute(e)) {
        next = { ...EMPTY, people: [], oldServer: true };
        if (manageRef.current) {
          try {
            const res = await api.get("/members", { timeoutMs: TIMEOUT_MS });
            next.people = (Array.isArray(res?.members) ? res.members : []).map(memberAsPerson);
            next.canManage = true;
          } catch (e2) {
            next = { ...EMPTY, oldServer: true, error: e2 };
          }
        }
      } else {
        next = (prev) => ({ ...prev, error: e });
      }
    }
    if (mine === seq.current) {
      setState(next);
      setLoading(false);
    }
    return typeof next === "function" ? null : next.people;
  }, [api]);

  useEffect(() => {
    setState(EMPTY);
    if (api) reload();
    return () => {
      seq.current += 1; // a read for the previous project never lands
    };
  }, [api, reload]);

  return { ...state, loading, reload };
}
