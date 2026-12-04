// The view's notices (sync warnings + coverage counts) as one list for the single status line
// above the results: duplicates dropped, things that need attention first, no ids or codes.
import { coverageText, detailWaitingText, goneText, ungroupedText } from "@/lib/viewGroups";

// The server's generic "details pending for N RFIs" sync warning; the detailWaiting notice says
// the same thing in the words people use, so it wins when both are present.
const DETAILS_PENDING = /^details pending for [\d,]+ RFIs?$/i;

// A disconnected project gets its own red banner (with what to do), never a line here.
export const isDisconnectedWarning = (w) => /disconnected/i.test(String(w || ""));

const num = (v) => Number(v ?? 0) || 0;

/**
 * @returns {{key: string, text: string, attention: boolean}[]} — `attention` marks a sync warning
 * (data may be out of date, a filter could not apply); the rest is informational. Attention first.
 */
export function buildNotices({ warnings = [], historyUnread = 0, goneFromAcc = 0, ungrouped = 0, detailWaiting = 0 } = {}) {
  const seen = new Set();
  const out = [];
  const add = (key, text, attention = false) => {
    const t = String(text || "").trim();
    const fold = t.toLowerCase();
    if (!t || seen.has(fold)) return;
    seen.add(fold);
    out.push({ key, text: t, attention });
  };
  for (const raw of warnings || []) {
    const w = String(raw || "").trim();
    if (!w || isDisconnectedWarning(w)) continue;
    if (DETAILS_PENDING.test(w)) {
      if (num(detailWaiting) <= 0) add(`w:${w}`, w); // informational, like the notice it duplicates
      continue;
    }
    add(`w:${w}`, w, true);
  }
  if (num(historyUnread) > 0) add("coverage", coverageText(historyUnread));
  if (num(goneFromAcc) > 0) add("gone", goneText(goneFromAcc));
  if (num(ungrouped) > 0) add("ungrouped", ungroupedText(ungrouped));
  if (num(detailWaiting) > 0) add("detailWaiting", detailWaitingText(detailWaiting));
  return [...out.filter((x) => x.attention), ...out.filter((x) => !x.attention)];
}