const PREFIX = "cadm:view:";
const MAX_ENTRIES = 10;

const key = (view, q) => `${PREFIX}${view}:${q ?? ""}`;

export function saveView(view, q, data) {
  try {
    const k = key(view, q);
    const ls = window.localStorage;
    const entries = [];
    for (let i = 0; i < ls.length; i++) {
      const name = ls.key(i);
      if (name && name.startsWith(PREFIX) && name !== k) {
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

export function loadView(view, q) {
  try {
    const raw = window.localStorage.getItem(key(view, q));
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && "data" in parsed ? parsed.data : null;
  } catch {
    return null;
  }
}
