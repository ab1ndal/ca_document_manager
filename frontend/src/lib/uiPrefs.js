// Small per-user layout choices (e.g. Needs review shown or hidden), remembered in this browser.
// Not under the `cadm:` cache prefix on purpose: sign-out clears caches, not a person's layout.
const PREFIX = "cadm-ui:";

export const uiPrefKey = (userId, name) => `${PREFIX}${userId || "anon"}:${name}`;

/** Stored boolean, else `fallback` (also when storage is unavailable). */
export function readUiFlag(userId, name, fallback = false) {
  try {
    const raw = window.localStorage.getItem(uiPrefKey(userId, name));
    return raw === "1" ? true : raw === "0" ? false : fallback;
  } catch {
    return fallback;
  }
}

export function writeUiFlag(userId, name, value) {
  try {
    window.localStorage.setItem(uiPrefKey(userId, name), value ? "1" : "0");
  } catch {
    /* best-effort */
  }
}
