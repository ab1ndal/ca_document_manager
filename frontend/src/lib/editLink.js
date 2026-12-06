// The "Edit views" deep link: `?edit=views` (or App's one-shot `initialEdit`) opens the RFI
// page with the views editor. Honoured only for people with `edit_rules` in conditions mode;
// read once, then dropped from the URL so a reload does not reopen it.

export const EDIT_PARAM = "edit";
export const EDIT_VIEWS = "views";

/** "views" when the link (URL or `initialEdit`) asks for the views editor and may open it, else null. */
export function initialEditSheet({ search = "", initialEdit = null, canEditRules = false, conditions = true }) {
  if (!canEditRules || !conditions) return null;
  let fromUrl = null;
  try {
    fromUrl = new URLSearchParams(search).get(EDIT_PARAM);
  } catch {
    fromUrl = null;
  }
  return fromUrl === EDIT_VIEWS || initialEdit === EDIT_VIEWS ? EDIT_VIEWS : null;
}

/** `url` (path + query + hash) without the `edit` parameter; every other part kept. */
export function withoutEditParam(url) {
  const [beforeHash, ...hashParts] = String(url ?? "").split("#");
  const hash = hashParts.length ? `#${hashParts.join("#")}` : "";
  const [path, query = ""] = beforeHash.split("?");
  const params = new URLSearchParams(query);
  params.delete(EDIT_PARAM);
  const rest = params.toString();
  return `${path}${rest ? `?${rest}` : ""}${hash}`;
}
