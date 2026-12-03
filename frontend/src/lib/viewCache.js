// Browser caches are keyed by project: `cadm:{projectId}:<kind>`. Everything under `cadm:` is
// this app's and is cleared on sign-out.

import { DEFAULT_GROUP } from "./viewGroups.js";

const PREFIX = "cadm:";
const VIEW_MARK = ":view:";
const MAX_ENTRIES = 10; // saved views, across all projects

/** The localStorage key for a project's cache of `kind` (e.g. "lookups", "increments"). */
export const projectKey = (projectId, kind) => `${PREFIX}${projectId}:${kind}`;

// The default group keeps the plain key (entries cached before groups still read); another
// group adds "@group" after the view, so groups never share an entry.
const viewKey = (projectId, view, q, group) => {
  const g = group && group !== DEFAULT_GROUP ? `@${group}` : "";
  return projectKey(projectId, `view:${view}${g}:${q ?? ""}`);
};

const isViewKey = (name) => !!name && name.startsWith(PREFIX) && name.includes(VIEW_MARK);

export function saveView(projectId, view, q, data, group) {
  try {
    const k = viewKey(projectId, view, q, group);
    const ls = window.localStorage;
    const entries = [];
    for (let i = 0; i < ls.length; i++) {
      const name = ls.key(i);
      if (isViewKey(name) && name !== k) {
        let savedAt = 0;
        try { savedAt = JSON.parse(ls.getItem(name))?.savedAt ?? 0; } catch { /* corrupt: evict first */ }
        entries.push([name, savedAt]);
      }
    }
    entries.sort((a, b) => a[1] - b[1]);
    while (entries.length > MAX_ENTRIES - 1) ls.removeItem(entries.shift()[0]);
    ls.setItem(k, JSON.stringify({ savedAt: Date.now(), data }));
  } catch { /* storage unavailable or full: caching is best-effort */ }
}

export function readView(projectId, view, q, group) {
  try {
    const raw = window.localStorage.getItem(viewKey(projectId, view, q, group));
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && "data" in parsed ? parsed.data : null;
  } catch {
    return null;
  }
}

/** Remove every `cadm:` key (all projects, plus the last-project choice). Called on sign-out. */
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
}
