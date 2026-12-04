// Browser caches are keyed by project: `cadm:{projectId}:<kind>`. Everything under `cadm:` is
// this app's and is cleared on sign-out.
//
// Small caches (lookups, settings) live in localStorage under `projectKey`. Whole view payloads
// live in IndexedDB (localStorage's ~5 MB quota silently dropped large views): one store holds
// the payloads, a second small one holds {key, savedAt} for eviction, so eviction never reads a
// payload. Without IndexedDB there is simply no view cache. Every call is best-effort: nothing
// here throws or rejects.

import { DEFAULT_GROUP } from "./viewGroups.js";

const PREFIX = "cadm:";
const VIEW_MARK = ":view:";
export const MAX_ENTRIES = 10; // saved views, across all projects
const DB_NAME = "cadm-views";
const DB_VERSION = 1;
const PAYLOADS = "payloads";
const META = "meta";
const CLEAR_WAIT_MS = 1500;

/** The localStorage key for a project's cache of `kind` (e.g. "lookups", "increments"). */
export const projectKey = (projectId, kind) => `${PREFIX}${projectId}:${kind}`;

// The default group keeps the plain key; another group adds "@group" after the view, so groups
// never share an entry.
export const viewKey = (projectId, view, q, group) => {
  const g = group && group !== DEFAULT_GROUP ? `@${group}` : "";
  return projectKey(projectId, `view:${view}${g}:${q ?? ""}`);
};

const isViewKey = (name) => !!name && name.startsWith(PREFIX) && name.includes(VIEW_MARK);

// ------------------------------------------------------------------ storage adapters

const reqDone = (req) =>
  new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });

const txDone = (tx) =>
  new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error);
  });

function openDb(idb) {
  return new Promise((resolve, reject) => {
    const req = idb.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(PAYLOADS)) db.createObjectStore(PAYLOADS);
      if (!db.objectStoreNames.contains(META)) db.createObjectStore(META, { keyPath: "key" });
    };
    req.onsuccess = () => {
      const db = req.result;
      // Another tab upgrading the database: let it, this tab reopens on its next call.
      db.onversionchange = () => {
        db.close();
        dbPromise = null;
      };
      resolve(db);
    };
    req.onerror = () => reject(req.error);
    req.onblocked = () => reject(new Error("indexedDB blocked"));
  });
}

let dbPromise = null;

/** The view store over IndexedDB (`idb` = the `indexedDB` factory); null when unavailable. */
export function indexedDbViewStore(idb) {
  if (!idb || typeof idb.open !== "function") return null;
  const db = () => {
    if (!dbPromise) {
      dbPromise = openDb(idb).catch((e) => {
        dbPromise = null;
        throw e;
      });
    }
    return dbPromise;
  };
  return {
    async get(key) {
      const tx = (await db()).transaction(PAYLOADS, "readonly");
      return reqDone(tx.objectStore(PAYLOADS).get(key));
    },
    async put(key, data, savedAt) {
      const tx = (await db()).transaction([PAYLOADS, META], "readwrite");
      tx.objectStore(PAYLOADS).put(data, key);
      tx.objectStore(META).put({ key, savedAt });
      return txDone(tx);
    },
    async listMeta() {
      const tx = (await db()).transaction(META, "readonly");
      return reqDone(tx.objectStore(META).getAll());
    },
    async remove(keys) {
      if (!keys.length) return;
      const tx = (await db()).transaction([PAYLOADS, META], "readwrite");
      for (const k of keys) {
        tx.objectStore(PAYLOADS).delete(k);
        tx.objectStore(META).delete(k);
      }
      return txDone(tx);
    },
    async clear() {
      const tx = (await db()).transaction([PAYLOADS, META], "readwrite");
      tx.objectStore(PAYLOADS).clear();
      tx.objectStore(META).clear();
      return txDone(tx);
    },
  };
}

/** An in-memory view store with the same interface (tests). */
export function memoryViewStore() {
  const payloads = new Map();
  const meta = new Map();
  return {
    async get(key) { return payloads.get(key); },
    async put(key, data, savedAt) { payloads.set(key, data); meta.set(key, { key, savedAt }); },
    async listMeta() { return [...meta.values()]; },
    async remove(keys) { keys.forEach((k) => { payloads.delete(k); meta.delete(k); }); },
    async clear() { payloads.clear(); meta.clear(); },
    _payloads: payloads,
  };
}

let store; // undefined = not chosen yet; null = no view cache

function defaultStore() {
  try {
    return indexedDbViewStore(typeof indexedDB !== "undefined" ? indexedDB : null);
  } catch {
    return null;
  }
}

function viewStore() {
  if (store === undefined) {
    store = defaultStore();
    purgeLegacyViewEntries();
  }
  return store;
}

/** Use `s` as the view store (null = no cache); `undefined` goes back to IndexedDB. Tests. */
export function setViewStore(s) {
  store = s;
}

/** Remove view payloads older builds kept in localStorage (they only waste its quota). */
export function purgeLegacyViewEntries() {
  try {
    const ls = window.localStorage;
    const names = [];
    for (let i = 0; i < ls.length; i++) {
      const name = ls.key(i);
      if (isViewKey(name)) names.push(name);
    }
    names.forEach((name) => ls.removeItem(name));
  } catch { /* storage unavailable: nothing to purge */ }
}

// ------------------------------------------------------------------ view payloads

/** Cache a view response; keeps the newest MAX_ENTRIES (by savedAt). Never rejects. */
export async function saveView(projectId, view, q, data, group) {
  const s = viewStore();
  if (!s) return;
  try {
    const k = viewKey(projectId, view, q, group);
    await s.put(k, data, Date.now());
    const meta = (await s.listMeta()).filter((m) => m && m.key !== k);
    meta.sort((a, b) => (a.savedAt ?? 0) - (b.savedAt ?? 0));
    const extra = meta.length - (MAX_ENTRIES - 1);
    if (extra > 0) await s.remove(meta.slice(0, extra).map((m) => m.key));
  } catch { /* storage unavailable or full: caching is best-effort */ }
}

/** The cached response of a view, or null. Never rejects. */
export async function readView(projectId, view, q, group) {
  const s = viewStore();
  if (!s) return null;
  try {
    const data = await s.get(viewKey(projectId, view, q, group));
    return data === undefined ? null : data;
  } catch {
    return null;
  }
}

/**
 * Remove every `cadm:` localStorage key (all projects, plus the last-project choice) at once and
 * every cached view. Called on sign-out; resolves when done (at most ~1.5 s), never rejects.
 */
export function clearAllCaches() {
  try {
    const ls = window.localStorage;
    const names = [];
    for (let i = 0; i < ls.length; i++) {
      const name = ls.key(i);
      if (name && name.startsWith(PREFIX)) names.push(name);
    }
    names.forEach((name) => ls.removeItem(name));
  } catch { /* storage unavailable: nothing to clear */ }
  const s = viewStore();
  if (!s) return Promise.resolve();
  let timer;
  const cleared = Promise.resolve()
    .then(() => s.clear())
    .catch(() => {});
  const timeout = new Promise((resolve) => {
    timer = setTimeout(resolve, CLEAR_WAIT_MS);
  });
  return Promise.race([cleared, timeout]).finally(() => clearTimeout(timer));
}
