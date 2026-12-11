import { API_BASE } from "./api";

// Local-only sign-in that skips Microsoft Entra. It pairs with the backend's AUTH_MODE=dev, which
// ignores the bearer token. `env.DEV` is false in every production build (Vite replaces it
// statically), so the bypass cannot be switched on there by any setting.
export const DEV_TOKEN = "dev-local";
export const DEV_BANNER = "Dev sign-in — local only";

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]"]);

export function devAuthEnabled(env = import.meta.env, apiBase = API_BASE) {
  if (env.DEV !== true || env.VITE_AUTH_MODE !== "dev") return false;
  try {
    return LOCAL_HOSTS.has(new URL(apiBase).hostname);
  } catch {
    return false;
  }
}
