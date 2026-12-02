// "Find RFI" by number: GET /rfis/find (stored RFIs of the project, open or closed) and the
// `?rfi=<number>` deep link. Results carry the RFI id only to open the detail panel; it is never
// shown.
import { AuthError } from "./api.js";
import { describeSetupError } from "./setup.js";

export const RFI_PARAM = "rfi";

export const findPath = (text) => `/rfis/find?number=${encodeURIComponent(String(text ?? "").trim())}`;

/** The result to open at once: only a single match (several -> the list to pick from). */
export const directPick = (rfis) => (Array.isArray(rfis) && rfis.length === 1 ? rfis[0] : null);

/** Arrow-key step through `count` options from `index` (-1 = none yet), wrapping. */
export function stepActive(index, delta, count) {
  if (!count) return -1;
  if (index < 0) return delta > 0 ? 0 : count - 1;
  return (index + delta + count) % count;
}

export const noMatchText = (text) => `No RFI numbered “${String(text ?? "").trim()}”.`;

/** A failed search in words: a bad number, else the app's shared error words. */
export function findErrorText(err) {
  if (err?.status === 400) return "Type an RFI number, e.g. 02027.";
  if (err instanceof AuthError) return "Your sign-in has expired — please sign in again.";
  return describeSetupError(err, "Couldn't search right now — try again.");
}

export const readRfiParam = (search) => (new URLSearchParams(search || "").get(RFI_PARAM) || "").trim();

/** `search` with `?rfi=` set to `number` (or removed when empty), other params kept. */
export function searchWithRfi(search, number) {
  const params = new URLSearchParams(search || "");
  const value = String(number ?? "").trim();
  if (value) params.set(RFI_PARAM, value);
  else params.delete(RFI_PARAM);
  const out = params.toString();
  return out ? `?${out}` : "";
}

/** Set (or with "" remove) `?rfi=` in the address bar, without a history entry. */
export function writeRfiParam(number) {
  const { pathname, search, hash } = window.location;
  window.history.replaceState({}, "", `${pathname}${searchWithRfi(search, number)}${hash}`);
}
