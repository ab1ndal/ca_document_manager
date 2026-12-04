// Browser caches are keyed by signed-in user and project: `cadm:@{user}:{projectId}:<kind>`
// once `setCacheUser` named the user (the Entra object id), so on a shared PC one person never
// reads another's cached RFIs; setting the user purges every other user's (and pre-user) project
// entries. Before that the key is `cadm:{projectId}:<kind>`. Everything under `cadm:` is this
// app's and is cleared on sign-out.
//
// Small caches (lookups, settings) live in localStorage under `projectKey`. Whole view payloads
// live in IndexedDB (localStorage's ~5 MB quota silently dropped large views): one store holds
// the payloads, a second small one holds {key, savedAt} for eviction, so eviction never reads a
// payload. A save writes the payload and evicts in ONE transaction, so concurrent saves never
// evict from a stale view of the ages. Without IndexedDB there is simply no view cache. Every
// call is best-effort: nothing here throws or rejects. After `clearAllCaches` (sign-out) nothing
// is cached again until the page reloads (the sign-out redirect does that).

import { DEFAULT_GROUP } from "./viewGroups.js";

const PREFIX = "cadm:";
const VIEW_MARK = ":view:";
export const MAX_ENTRIES = 10; // saved views, across all projects
const DB_NAME = "cadm-views";
const DB_VERSION = 1;
const PAYLOADS = "payloads";
const META = "meta";
const CLEAR_WAIT_MS = 1500;

let cacheUser = null; // the signed-in user's key segment ("@<oid>"), null = not set

/** The localStorage key for a project's cache of `kind` (e.g. "lookups", "increments"). */
export const projectKey = (projectId, kind) =>
  cacheUser ? `${PREFIX}${cacheUser}:${projectId}:${kind}` : `${PREFIX}${projectId}:${kind}`;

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
    // Put `key` and keep the newest `max` entries, in one readwrite transaction (eviction reads
    // the ages inside it). `ok()` is asked right before the transaction starts: false = skip.
    async save(key, data, savedAt, max, ok = () => true) {
      const d = await db();
      if (!ok()) return;
      const tx = d.transaction([PAYLOADS, META], "readwrite");
      const payloads = tx.objectStore(PAYLOADS);
      const meta = tx.objectStore(META);
      payloads.put(data, key);
      meta.put({ key, savedAt });
      const all = meta.getAll();
      all.onsuccess = () => {
        for (const k of evictable(all.result, max)) {
          payloads.delete(k);
          meta.delete(k);
        }
      };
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

/** The keys to evict so that at most `max` of the `meta` entries ({key, savedAt}) stay: the
 * oldest by savedAt. */
function evictable(meta, max) {
  const list = (meta || []).filter(Boolean);
  list.sort((a, b) => (a.savedAt ?? 0) - (b.savedAt ?? 0));
  const extra = list.length - max;
  return extra > 0 ? list.slice(0, extra).map((m) => m.key) : [];
}

/** An in-memory view store with the same interface (tests). `save` is atomic (no await). */
export function memoryViewStore() {
  const payloads = new Map();
  const meta = new Map();
  return {
    async get(key) { return payloads.get(key); },
    async put(key, data, savedAt) { payloads.set(key, data); meta.set(key, { key, savedAt }); },
    async save(key, data, savedAt, max, ok = () => true) {
      if (!ok()) return;
      payloads.set(key, data);
      meta.set(key, { key, savedAt });
      for (const k of evictable([...meta.values()], max)) {
        payloads.delete(k);
        meta.delete(k);
      }
    },
    async listMeta() { return [...meta.values()]; },
    async remove(keys) { keys.forEach((k) => { payloads.delete(k); meta.delete(k); }); },
    async clear() { payloads.clear(); meta.clear(); },
    _payloads: payloads,
  };
}

let store; // undefined = not chosen yet; null = no view cache
let signedOut = false; // set by clearAllCaches: no view is cached again (until reload)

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

/** Use `s` as the view store (null = no cache); `undefined` goes back to IndexedDB. Caching
 * starts again (as after a reload). Tests. */
export function setViewStore(s) {
  store = s;
  signedOut = false;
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

// ------------------------------------------------------------------ signed-in user

// A per-project entry (`cadm:<something>:<kind>`) as opposed to an app-wide one such as
// `cadm:lastProject` (no second colon), which is kept.
const isProjectEntry = (name) => !!name && name.startsWith(PREFIX) && name.indexOf(":", PREFIX.length) > -1;

/**
 * Key every cache by the signed-in user (`oid` = Entra object id, e.g. MSAL
 * `account.localAccountId`) and purge the project entries of anyone else (localStorage and
 * cached views; also entries written before users were keyed). Call on sign-in, before any
 * project cache is read. Same user again: nothing to do. `null` forgets the user (no purge).
 * Resolves when the purge is done; never rejects.
 */
export async function setCacheUser(oid) {
  const next = oid ? `@${encodeURIComponent(String(oid))}` : null;
  if (next === cacheUser) return;
  cacheUser = next;
  if (!next) return;
  const mine = `${PREFIX}${next}:`;
  const foreign = (name) => isProjectEntry(name) && !name.startsWith(mine);
  try {
    const ls = window.localStorage;
    const names = [];
    for (let i = 0; i < ls.length; i++) {
      const name = ls.key(i);
      if (foreign(name)) names.push(name);
    }
    names.forEach((name) => ls.removeItem(name));
  } catch { /* storage unavailable: nothing to purge */ }
  const s = viewStore();
  if (!s) return;
  try {
    const meta = await s.listMeta();
    await s.remove((meta || []).map((m) => m?.key).filter(foreign));
  } catch { /* best-effort: a later purge (next sign-in) catches up */ }
}

// ------------------------------------------------------------------ view payloads

/** Cache a view response; keeps the newest MAX_ENTRIES (by savedAt), saved and evicted in one
 * transaction. A no-op once signed out (`clearAllCaches`), also for a save already under way
 * whose write had not started. Never rejects. */
export async function saveView(projectId, view, q, data, group) {
  if (signedOut) return;
  const s = viewStore();
  if (!s) return;
  try {
    const k = viewKey(projectId, view, q, group);
    await s.save(k, data, Date.now(), MAX_ENTRIES, () => !signedOut);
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
  signedOut = true; // first: a save that has not started writing never will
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
