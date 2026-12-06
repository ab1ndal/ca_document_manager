// RFI attachment downloads (project-scoped, by RFI id: the server resolves the RFI's own folder,
// so no folder or file ids travel from the browser). Shared by the table's Download cell and the
// detail panel.
import { AccDisconnectedError, ApiError, NotFoundError, TimeoutError } from "./api.js";
import { formatDate } from "./dates.js";
import { DEFAULT_KIND, kindUi } from "./itemKinds.js";
import { DOWNLOAD_UNAVAILABLE_TEXT, isDownloadUnavailable } from "./submittalDetail.js";

// A zip of every file (up to 500 MB) is cut off by the server at ~200 s (Azure ends requests
// at ~230 s), so wait a little longer than that and no more.
export const ZIP_TIMEOUT_MS = 220000;
export const FILE_TIMEOUT_MS = 120000;
export const LIST_TIMEOUT_MS = 15000;

const itemPath = (kind, id) => `/${kindUi(kind).path}/${encodeURIComponent(id)}/attachments`;
const rfiPath = (rfiId) => itemPath(DEFAULT_KIND, rfiId);

/**
 * Every file of one item of `kind` as a zip (`refs`: only those files). `api` is the
 * project-scoped api (`api.forProject(id)`). Resolves to the zip Blob.
 */
export function fetchItemZip(api, { kind = DEFAULT_KIND, id, refs } = {}) {
  return api.blob(`${itemPath(kind, id)}/zip`, { body: refs ? { refs } : {}, timeoutMs: ZIP_TIMEOUT_MS });
}

/** One file of an item of `kind` by the opaque `ref` the server gave. */
export function fetchItemFile(api, { kind = DEFAULT_KIND, id, ref } = {}) {
  return api.blob(`${itemPath(kind, id)}/file`, { body: { ref }, timeoutMs: FILE_TIMEOUT_MS });
}

/** `api` is the project-scoped api (`api.forProject(id)`). Resolves to the zip Blob. */
export function fetchRfiZip(api, { rfiId }) {
  return fetchItemZip(api, { kind: DEFAULT_KIND, id: rfiId });
}

/** One file by the opaque `ref` the server gave (detail payload or live listing). */
export function fetchRfiFile(api, { rfiId, ref }) {
  return fetchItemFile(api, { kind: DEFAULT_KIND, id: rfiId, ref });
}

export const REFRESHED_TEXT = "The file list was refreshed — try again.";

/**
 * Download one file; when the server no longer finds it (synced names are stale), read the
 * folder again instead (user-triggered). Resolves to {blob} or {refreshed: files}; other errors,
 * or a failed re-read, reject with the original error.
 */
export async function downloadFileOrRefresh(api, { rfiId, ref }) {
  try {
    return { blob: await fetchRfiFile(api, { rfiId, ref }) };
  } catch (e) {
    if (!(e instanceof NotFoundError)) throw e;
    try {
      return { refreshed: await listRfiFiles(api, rfiId) };
    } catch {
      throw e;
    }
  }
}

/** The RFI's files read from ACC now: [{name, ref, size, modifiedAt}]. */
export async function listRfiFiles(api, rfiId, { signal } = {}) {
  const res = await api.get(rfiPath(rfiId), { timeoutMs: LIST_TIMEOUT_MS, signal });
  return Array.isArray(res?.files) ? res.files : [];
}

/** Files to show: a live listing when there is one, else the synced names (with refs). */
export function attachmentList(detail, live) {
  if (Array.isArray(live)) return live;
  if (Array.isArray(detail?.attachments)) return detail.attachments;
  if (Array.isArray(detail?.attachmentNames)) return detail.attachmentNames.map((name) => ({ name, ref: null }));
  return [];
}

/** Save a Blob as `filename` through a temporary link. */
export function saveBlob(blob, filename) {
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

const UNITS = ["B", "KB", "MB", "GB"];

export function formatBytes(n) {
  if (typeof n !== "number" || !Number.isFinite(n) || n < 0) return "";
  let value = n;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const shown = unit === 0 || value >= 10 ? Math.round(value) : Math.round(value * 10) / 10;
  return `${shown} ${UNITS[unit]}`;
}

/**
 * "1.5 MB · Nov 30, 2026" with whatever is known. A file attached to a response says so
 * ("From a response · Nov 20, 2026", the day it was added) unless `origin` is false (it is
 * already shown under its response).
 */
export function fileMeta(file, { origin = true } = {}) {
  const fromResponse = origin && file?.kind === "response";
  const day = file?.modifiedAt || (fromResponse ? file?.addedAt : null);
  // a file the source lists but has not received yet (submittals): said first, in words
  const pending = file?.uploaded === false ? "Not uploaded yet" : "";
  return [pending, fromResponse ? "From a response" : "", formatBytes(file?.size), day ? formatDate(day) : ""]
    .filter(Boolean)
    .join(" · ");
}

/** The synced files attached to one response (`detail.attachments[].responseId`). */
export function responseFiles(detail, responseId) {
  if (!responseId || !Array.isArray(detail?.attachments)) return [];
  return detail.attachments.filter((f) => f.kind === "response" && f.responseId === responseId);
}

const tooLarge = (e) => e instanceof ApiError && e.status === 413 && e.body?.error === "too_large";
const DISCONNECTED = "ACC is disconnected — downloads need an admin to reconnect.";

/** 503 `{error: "busy"}`: the download slots are full or ACC asked us to pause (temporary). */
export const isBusyError = (e) => e instanceof ApiError && e.status === 503 && e.body?.error === "busy";

function busyText(e) {
  const secs = e.body?.retryAfter;
  let when = "in a minute";
  if (typeof secs === "number" && Number.isFinite(secs)) {
    const n = Math.max(1, Math.round(secs));
    when = n > 90 ? "in a few minutes" : `in about ${n} second${n === 1 ? "" : "s"}`;
  }
  return `Downloads are busy right now. Try again ${when}.`;
}

export function downloadErrorText(e, number, kind = DEFAULT_KIND) {
  if (isDownloadUnavailable(e)) return DOWNLOAD_UNAVAILABLE_TEXT;
  if (e instanceof TimeoutError) return `Download of ${number || "the attachments"} timed out — please try again.`;
  if (e instanceof AccDisconnectedError) return DISCONNECTED;
  if (isBusyError(e)) return busyText(e);
  const noun = kindUi(kind).countOne;
  if (tooLarge(e)) {
    const who = number || `This ${noun}`;
    return `${who} has too many or too large files for one zip (limit ${e.body.maxFiles} files, ${e.body.maxMb} MB). Download the files one at a time from the ${noun}'s details.`;
  }
  return number ? `Couldn't download ${number}.` : `Couldn't download this ${noun}'s attachments.`;
}

export function fileErrorText(e, name, kind = DEFAULT_KIND) {
  if (isDownloadUnavailable(e)) return DOWNLOAD_UNAVAILABLE_TEXT;
  if (e instanceof TimeoutError) return `Download of ${name} timed out — please try again.`;
  if (e instanceof AccDisconnectedError) return DISCONNECTED;
  if (isBusyError(e)) return busyText(e);
  if (e instanceof NotFoundError) return `${name} is no longer in ACC. Reopen the ${kindUi(kind).countOne} to see its current files.`;
  if (tooLarge(e)) return `${name} is larger than ${e.body.maxMb} MB and can't be downloaded here. Open it in ACC.`;
  return `Couldn't download ${name}. Please try again.`;
}
