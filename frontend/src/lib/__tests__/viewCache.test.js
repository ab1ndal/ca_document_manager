import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import {
  clearAllCaches,
  indexedDbViewStore,
  memoryViewStore,
  purgeLegacyViewEntries,
  readView,
  projectKey,
  saveView,
  setCacheUser,
  setViewStore,
} from "../viewCache.js";

function fakeStorage() {
  const m = new Map();
  return {
    get length() { return m.size; },
    key: (i) => [...m.keys()][i] ?? null,
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
    _m: m,
  };
}

describe("viewCache", () => {
  let ls;
  let store;
  beforeEach(() => {
    ls = fakeStorage();
    vi.stubGlobal("window", { localStorage: ls });
    store = memoryViewStore();
    setViewStore(store);
  });
  afterEach(() => {
    setViewStore(undefined);
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("round-trips under a project-keyed name", async () => {
    await saveView("p1", "INC 3", "abc", { items: [1] });
    expect(await readView("p1", "INC 3", "abc")).toEqual({ items: [1] });
    expect(store._payloads.has("cadm:p1:view:INC 3:abc")).toBe(true);
    expect(await readView("p1", "INC 3", "other")).toBeNull();
  });

  it("keeps view payloads out of localStorage", async () => {
    await saveView("p1", "INC 3", "", { items: [1] });
    expect(ls._m.size).toBe(0);
  });

  it("keys by group: default and other groups never share an entry", async () => {
    await saveView("p1", "inc-1", "", { items: ["with"] });
    await saveView("p1", "inc-1", "", { items: ["closed"] }, "closed");
    expect(await readView("p1", "inc-1", "")).toEqual({ items: ["with"] });
    expect(await readView("p1", "inc-1", "", "with_nya")).toEqual({ items: ["with"] });
    expect(await readView("p1", "inc-1", "", "closed")).toEqual({ items: ["closed"] });
    expect(await readView("p1", "inc-1", "", "all")).toBeNull();
  });

  it("isolates projects: project A's entry is not readable as B", async () => {
    await saveView("A", "INC 3", "", { items: ["a"] });
    expect(await readView("B", "INC 3", "")).toBeNull();
    await saveView("B", "INC 3", "", { items: ["b"] });
    expect(await readView("A", "INC 3", "")).toEqual({ items: ["a"] });
    expect(await readView("B", "INC 3", "")).toEqual({ items: ["b"] });
  });

  it("never rejects when the store fails", async () => {
    const boom = async () => { throw new Error("x"); };
    setViewStore({ get: boom, put: boom, save: boom, listMeta: boom, remove: boom, clear: boom });
    await expect(saveView("p", "a", "", {})).resolves.toBeUndefined();
    expect(await readView("p", "a", "")).toBeNull();
    await expect(clearAllCaches()).resolves.toBeUndefined();
  });

  it("no store (IndexedDB unavailable) = no cache", async () => {
    setViewStore(null);
    await saveView("p", "a", "", { x: 1 });
    expect(await readView("p", "a", "")).toBeNull();
    expect(indexedDbViewStore(undefined)).toBeNull();
  });

  it("evicts the oldest view entries beyond 10 by metadata only", async () => {
    let t = 1000;
    vi.spyOn(Date, "now").mockImplementation(() => t++);
    const get = vi.spyOn(store, "get");
    for (let i = 0; i < 12; i++) await saveView(i % 2 ? "p" : "q", "v" + i, "", { i });
    expect(get).not.toHaveBeenCalled();
    expect(store._payloads.size).toBe(10);
    expect(await readView("q", "v0", "")).toBeNull();
    expect(await readView("p", "v1", "")).toBeNull();
    expect(await readView("p", "v11", "")).toEqual({ i: 11 });
  });

  it("re-saving a view refreshes its age instead of adding an entry", async () => {
    let t = 1000;
    vi.spyOn(Date, "now").mockImplementation(() => t++);
    for (let i = 0; i < 10; i++) await saveView("p", "v" + i, "", { i });
    await saveView("p", "v0", "", { i: "again" });
    await saveView("p", "v10", "", { i: 10 });
    expect(await readView("p", "v0", "")).toEqual({ i: "again" });
    expect(await readView("p", "v1", "")).toBeNull();
  });

  it("clearAllCaches removes every cadm: key and every cached view, nothing else", async () => {
    await saveView("p", "INC 1", "", {});
    ls.setItem("cadm:p:lookups", "{}");
    ls.setItem("cadm:lastProject", "p");
    ls.setItem("msal.token", "keep");
    await clearAllCaches();
    expect([...ls._m.keys()]).toEqual(["msal.token"]);
    expect(store._payloads.size).toBe(0);
    expect(await readView("p", "INC 1", "")).toBeNull();
  });

  it("a concurrent save never evicts an entry another save just refreshed", async () => {
    let t = 1000;
    vi.spyOn(Date, "now").mockImplementation(() => t++);
    for (let i = 0; i < 10; i++) await saveView("p", "v" + i, "", { i });
    // B's eviction (of the then-oldest v0) is held until A has re-saved v0
    let release;
    const gate = new Promise((r) => { release = r; });
    let held = false;
    setViewStore({
      ...store,
      async remove(keys) {
        if (!held) { held = true; await gate; }
        return store.remove(keys);
      },
    });
    const b = saveView("p", "b", "", { b: 1 });
    await new Promise((r) => setTimeout(r, 0)); // B has read the ages, waits to evict
    await saveView("p", "v0", "", { i: "fresh" });
    release();
    await b;
    expect(await readView("p", "v0", "")).toEqual({ i: "fresh" });
    expect(await readView("p", "b", "")).toEqual({ b: 1 });
    expect(store._payloads.size).toBe(10);
  });

  it("a save still in flight at sign-out never lands afterwards", async () => {
    let release;
    const gate = new Promise((r) => { release = r; });
    const gated = {
      ...store,
      async put(...a) { await gate; return store.put(...a); },
      async save(...a) { await gate; return store.save(...a); },
    };
    setViewStore(gated);
    const saving = saveView("p", "INC 1", "", { secret: 1 });
    const clearing = clearAllCaches();
    release();
    await Promise.all([saving, clearing]);
    expect(store._payloads.size).toBe(0);
    await saveView("p", "INC 2", "", { later: 1 }); // signed out: no more caching
    expect(store._payloads.size).toBe(0);
  });

  it("purges old localStorage view payloads, leaving other caches alone", () => {
    ls.setItem("cadm:p:view:INC 3:", "{}");
    ls.setItem("cadm:p:view:inc-1@closed:", "{}");
    ls.setItem("cadm:p:lookups", "{}");
    ls.setItem("msal.token", "keep");
    purgeLegacyViewEntries();
    expect([...ls._m.keys()].sort()).toEqual(["cadm:p:lookups", "msal.token"]);
  });
});

describe("viewCache per user", () => {
  let ls;
  let store;
  beforeEach(() => {
    ls = fakeStorage();
    vi.stubGlobal("window", { localStorage: ls });
    store = memoryViewStore();
    setViewStore(store);
  });
  afterEach(async () => {
    await setCacheUser(null);
    setViewStore(undefined);
    vi.unstubAllGlobals();
  });

  it("keys project caches and views by the signed-in user", async () => {
    await setCacheUser("oid-a");
    expect(projectKey("p1", "lookups")).toBe("cadm:@oid-a:p1:lookups");
    await saveView("p1", "INC 3", "", { items: ["a"] });
    expect(store._payloads.has("cadm:@oid-a:p1:view:INC 3:")).toBe(true);
    await setCacheUser("oid-b");
    expect(await readView("p1", "INC 3", "")).toBeNull();
  });

  it("setting the user purges other users' and pre-user entries, keeps app-wide keys", async () => {
    ls.setItem("cadm:p1:lookups", "{}");
    ls.setItem("cadm:@oid-b:p1:lookups", "{}");
    ls.setItem("cadm:@oid-a:p1:lookups", "{}");
    ls.setItem("cadm:lastProject", "p1");
    ls.setItem("ui:pref", "1");
    await store.put("cadm:p1:view:INC 3:", { items: ["old"] }, 1);
    await store.put("cadm:@oid-b:p1:view:INC 3:", { items: ["b"] }, 2);
    await store.put("cadm:@oid-a:p1:view:INC 3:", { items: ["a"] }, 3);
    await setCacheUser("oid-a");
    expect([...ls._m.keys()].sort()).toEqual(["cadm:@oid-a:p1:lookups", "cadm:lastProject", "ui:pref"]);
    expect([...store._payloads.keys()]).toEqual(["cadm:@oid-a:p1:view:INC 3:"]);
    expect(await readView("p1", "INC 3", "")).toEqual({ items: ["a"] });
  });

  it("the same user again purges nothing", async () => {
    await setCacheUser("oid-a");
    ls.setItem("cadm:p9:lookups", "{}");
    await setCacheUser("oid-a");
    expect(ls._m.has("cadm:p9:lookups")).toBe(true);
  });
});
