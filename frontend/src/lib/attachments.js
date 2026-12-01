// RFI attachment zip download (project-scoped /download-zip; the server only serves folders of
// RFIs stored in the project). Shared by the table's Download cell and the detail panel.
import { AccDisconnectedError, TimeoutError } from "./api.js";

// Zip downloads stream a file from ACC/S3, so they get a longer (but still bounded) timeout.
export const DOWNLOAD_TIMEOUT_MS = 120000;

/** `api` is the project-scoped api (`api.forProject(id)`). Resolves to the zip Blob. */
export function fetchRfiZip(api, { storageUrn, customIdentifier }) {
  return api.blob("/download-zip", {
    body: { storageUrn, customIdentifier },
    timeoutMs: DOWNLOAD_TIMEOUT_MS,
  });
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

export function downloadErrorText(e, customIdentifier) {
  if (e instanceof TimeoutError) return `Download of ${customIdentifier || "the attachments"} timed out — please try again.`;
  if (e instanceof AccDisconnectedError) return "ACC is disconnected — downloads need an admin to reconnect.";
  return customIdentifier ? `Couldn't download ${customIdentifier}.` : "Couldn't download this RFI's attachments.";
}
