// The view's notices (sync warnings + coverage counts) as one list for the single status line
// above the results: duplicates dropped, things that need attention first, no ids or codes.
import {
  UNLISTED_FAILED_TEXT,
  companyUnknownText,
  coverageText,
  detailFailingText,
  detailUnreadText,
  detailWaitingText,
  filesFailingText,
  goneFromSourceText,
  goneText,
  ungroupedText,
  unlistedText,
} from "@/lib/viewGroups";
import { DEFAULT_KIND, normalizeKind } from "@/lib/itemKinds";

// The server's generic "details pending for N RFIs" sync warning; the detailWaiting notice says
// the same thing in the words people use, so it wins when both are present.
const DETAILS_PENDING = /^details pending for [\d,]+ (RFIs?|submittals?)$/i;

// A disconnected project gets its own red banner (with what to do), never a line here.
export const isDisconnectedWarning = (w) => /disconnected/i.test(String(w || ""));

const num = (v) => Number(v ?? 0) || 0;

/**
 * Everyone's notice `roundsUnconfirmed` (top level of the group payload): reopened RFIs whose new
 * review round only the sync saw; they stay in "With NYA now" (not answered) until the ACC
 * activity log confirms the round.
 */
export function roundsUnconfirmedText(n) {
  const k = num(n);
  const which = k === 1 ? "1 reopened RFI is" : `${k.toLocaleString("en-US")} reopened RFIs are`;
  return `${which} kept in With NYA now until ${k === 1 ? "its" : "their"} new round is confirmed from the ACC activity log.`;
}

/**
 * @returns {{key: string, text: string, attention: boolean, rfis?: {id, number, title}[]}[]} —
 * `attention` marks a sync warning (data may be out of date, a filter could not apply); the rest
 * is informational. Attention first. `unlisted` (GET /coverage/unlisted, managers only): RFIs NYA
 * took part in that no shared view lists; its notice carries them (`rfis`, listed by number; the
 * server lists the first 200, `more` = how many it left out). `{failed: true}`: the check failed
 * (a quiet line, never dropped).
 *
 * Another kind (`kind`, e.g. "submittal"; `sourceName` its source's name) has its own counts:
 * `detailUnread` (not read in detail yet), `detailFailing`, `filesFailing`, `goneFromAcc` (gone
 * from the source) and `companyUnknown` (only the connected person is matched).
 */
export function buildNotices({
  warnings = [],
  historyUnread = 0,
  goneFromAcc = 0,
  ungrouped = 0,
  detailWaiting = 0,
  unlisted = null,
  kind = DEFAULT_KIND,
  sourceName = null,
  detailUnread = 0,
  detailFailing = 0,
  filesFailing = 0,
  companyUnknown = false,
  roundsUnconfirmed = 0,
} = {}) {
  const seen = new Set();
  const out = [];
  const add = (key, text, attention = false, extra = null) => {
    const t = String(text || "").trim();
    const fold = t.toLowerCase();
    if (!t || seen.has(fold)) return;
    seen.add(fold);
    out.push({ key, text: t, attention, ...(extra || {}) });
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
  if (normalizeKind(kind) !== DEFAULT_KIND) {
    if (num(detailUnread) > 0) add("detailUnread", detailUnreadText(detailUnread, kind));
    if (num(detailFailing) > 0) add("detailFailing", detailFailingText(detailFailing, kind, sourceName));
    if (num(filesFailing) > 0) add("filesFailing", filesFailingText(filesFailing, kind));
    if (num(goneFromAcc) > 0) add("gone", goneFromSourceText(goneFromAcc, kind, sourceName));
    if (companyUnknown === true) add("companyUnknown", companyUnknownText(kind));
    return [...out.filter((x) => x.attention), ...out.filter((x) => !x.attention)];
  }
  if (num(historyUnread) > 0) add("coverage", coverageText(historyUnread));
  if (num(goneFromAcc) > 0) add("gone", goneText(goneFromAcc));
  if (num(ungrouped) > 0) add("ungrouped", ungroupedText(ungrouped));
  if (num(detailWaiting) > 0) add("detailWaiting", detailWaitingText(detailWaiting));
  if (num(roundsUnconfirmed) > 0) add("roundsUnconfirmed", roundsUnconfirmedText(roundsUnconfirmed));
  const missing = Array.isArray(unlisted?.rfis) ? unlisted.rfis.filter((r) => r && r.id) : [];
  const total = num(unlisted?.count);
  if (total > 0) add("unlisted", unlistedText(total), false, { rfis: missing, more: Math.max(0, total - missing.length) });
  if (unlisted?.failed === true) add("unlistedFailed", UNLISTED_FAILED_TEXT);
  return [...out.filter((x) => x.attention), ...out.filter((x) => !x.attention)];
}