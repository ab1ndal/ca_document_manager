import { useEffect, useState } from "react";

/** How many stored RFIs the detail panel keeps in memory (the open one and its neighbours). */
export const DETAIL_CACHE_MAX = 6;
/** Wait after a detail has loaded before reading its neighbours (a quick step cancels it). */
export const PREFETCH_DELAY_MS = 300;

/**
 * Small in-memory copy of stored RFI details by id, oldest dropped first once over `max`.
 * Only a head start for Previous / Next: a copy is shown at once and then replaced by a fresh read.
 */
export function createDetailCache(max = DETAIL_CACHE_MAX) {
  const map = new Map();
  return {
    get: (id) => (id && map.has(id) ? map.get(id) : null),
    has: (id) => map.has(id),
    set(id, detail) {
      if (!id || !detail) return;
      map.delete(id); // re-insert = most recent
      map.set(id, detail);
      while (map.size > max) map.delete(map.keys().next().value);
    },
    clear: () => map.clear(),
    get size() {
      return map.size;
    },
  };
}

/** The detail panel's cache: one per mounted panel, emptied when it closes or the project's api changes. */
export function useDetailCache(api, open) {
  const [cache] = useState(createDetailCache);
  useEffect(() => {
    if (!open) cache.clear();
  }, [open, cache]);
  useEffect(() => () => cache.clear(), [api, cache]);
  return cache;
}

/**
 * Once the open RFI's fresh detail has loaded (`ready`), and after PREFETCH_DELAY_MS, reads the
 * previous and next RFI not yet in `cache`. Those reads are aborted on any step, close or
 * project change, and never surface an error: a failed one is only a cache miss.
 */
export function useNeighbourPrefetch(cache, { api, open, ready, prevId, nextId, path, timeoutMs }) {
  useEffect(() => {
    if (!open || !ready) return undefined;
    const ids = [prevId, nextId].filter((id, i, all) => id && all.indexOf(id) === i && !cache.has(id));
    if (!ids.length) return undefined;
    const ctrl = new AbortController();
    const timer = setTimeout(() => {
      for (const id of ids) {
        api
          .get(path(id), { timeoutMs, signal: ctrl.signal })
          .then((detail) => {
            if (!ctrl.signal.aborted) cache.set(id, detail);
          })
          .catch(() => {}); // a failed prefetch is only a miss; the real read reports errors
      }
    }, PREFETCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
      ctrl.abort();
    };
  }, [api, open, ready, prevId, nextId, path, timeoutMs, cache]);
}
