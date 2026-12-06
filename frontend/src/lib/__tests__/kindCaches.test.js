// Per (project, document kind) browser caches (submittals plan Task 11): RFI keys stay byte-
// identical to today's, another kind never reads an RFI entry, and the remembered kind is a
// per-user project entry purged on sign-out.
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { clearAllCaches, memoryViewStore, projectKey, setCacheUser, setViewStore } from "../viewCache.js";
import { readCachedViews, readRememberedView, rememberView, saveCachedViews } from "../views.js";
import { readCachedFieldCatalog, readCachedFieldSource, saveCachedFieldCatalog } from "../fieldCatalog.js";
import { readCachedLookups, saveCachedLookups } from "../lookups.js";
import { kindCacheName } from "../itemKinds.js";
import { readRememberedKind, rememberKind } from "../kindLocation.js";

function fakeStorage() {
  const m = new Map();
  return {
    get length() {
      return m.size;
    },
    key: (i) => [...m.keys()][i] ?? null,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    clear: () => m.clear(),
    _m: m,
  };
}

const LISTING = { mode: "conditions", canCreateShared: true, views: [{ id: "inc-3", name: "INC 3", visibility: "shared" }], notices: [] };
const SUB_LISTING = { mode: "conditions", canCreateShared: true, views: [{ id: "sub-all", name: "All submittals", visibility: "shared" }], notices: [] };
const CATALOG = { projectId: "P", version: 3, fields: [{ key: "title", name: "Title" }] };

describe("per-kind caches", () => {
  let ls;
  beforeEach(async () => {
    ls = fakeStorage();
    vi.stubGlobal("localStorage", ls);
    vi.stubGlobal("window", { localStorage: ls });
    setViewStore(memoryViewStore());
    await setCacheUser("user-1");
  });
  afterEach(async () => {
    await setCacheUser(null);
    setViewStore(undefined);
    vi.unstubAllGlobals();
  });

  it("keeps the RFI keys byte-identical to today's", () => {
    saveCachedViews("P", LISTING);
    rememberView("P", "inc-3");
    saveCachedFieldCatalog("P", CATALOG);
    saveCachedLookups("P", { people: { u: "Jane" } });
    const keys = [...ls._m.keys()].sort();
    expect(keys).toEqual(["cadm:@user-1:P:fieldCatalog", "cadm:@user-1:P:lookups", "cadm:@user-1:P:selectedView", "cadm:@user-1:P:views"]);
    expect(kindCacheName("views", "rfi")).toBe("views");
    expect(kindCacheName("views", undefined)).toBe("views");
    expect(kindCacheName("views", "submittal")).toBe("views:submittal");
  });

  it("never hands an RFI entry to another kind, and a submittal write leaves the RFI keys alone", () => {
    saveCachedViews("P", LISTING);
    rememberView("P", "inc-3");
    saveCachedFieldCatalog("P", CATALOG);
    saveCachedLookups("P", { people: { u: "Jane" } });
    const before = new Map(ls._m);

    expect(readCachedViews("P", "submittal")).toBeNull();
    expect(readRememberedView("P", "submittal")).toBeNull();
    expect(readCachedFieldCatalog("P", "submittal")).toBeNull();
    expect(readCachedFieldSource("P", "submittal")).toBeNull();
    expect(readCachedLookups("P", "submittal")).toBeNull();

    saveCachedViews("P", SUB_LISTING, "submittal");
    rememberView("P", "sub-all", "submittal");
    saveCachedFieldCatalog("P", { ...CATALOG, version: 9 }, "submittal");
    for (const [k, v] of before) expect(ls._m.get(k)).toBe(v);
    expect(readCachedViews("P", "submittal").views[0].id).toBe("sub-all");
    expect(readCachedViews("P").views[0].id).toBe("inc-3");
    expect(readRememberedView("P", "submittal")).toBe("sub-all");
    expect(readRememberedView("P")).toBe("inc-3");
    expect(readCachedFieldCatalog("P").version).toBe(3);
    expect(readCachedFieldCatalog("P", "submittal").version).toBe(9);
    expect(ls._m.has("cadm:@user-1:P:views:submittal")).toBe(true);
    expect(ls._m.has("cadm:@user-1:P:selectedView:submittal")).toBe(true);
  });

  it("remembers the kind under projectKey(pid, 'itemKind') and forgets it on sign-out", async () => {
    expect(readRememberedKind("P")).toBeNull();
    rememberKind("P", "submittal");
    expect(ls.getItem(projectKey("P", "itemKind"))).toBe("submittal");
    expect(projectKey("P", "itemKind")).toBe("cadm:@user-1:P:itemKind");
    expect(readRememberedKind("P")).toBe("submittal");
    ls.setItem(projectKey("Q", "itemKind"), "bogus");
    expect(readRememberedKind("Q")).toBeNull(); // an unknown kind is never remembered
    await clearAllCaches();
    expect(ls.getItem(projectKey("P", "itemKind"))).toBeNull();
    expect(readRememberedKind("P")).toBeNull();
  });
});
