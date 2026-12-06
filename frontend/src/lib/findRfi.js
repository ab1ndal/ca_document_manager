// "Find RFI" by number: the RFI wording of lib/findItem.js (the `?rfi=` deep link included).
import { DEFAULT_KIND } from "./itemKinds.js";
import { readItemParam, searchWithItem, writeItemParam } from "./findItem.js";

export { directPick, findErrorText, findPath, noMatchText, stepActive } from "./findItem.js";

export const RFI_PARAM = "rfi";

export const readRfiParam = (search) => readItemParam(search, DEFAULT_KIND);

/** `search` with `?rfi=` set to `number` (or removed when empty), other params kept. */
export const searchWithRfi = (search, number) => searchWithItem(search, number, DEFAULT_KIND);

/** Set (or with "" remove) `?rfi=` in the address bar, without a history entry. */
export const writeRfiParam = (number) => writeItemParam(number, DEFAULT_KIND);
