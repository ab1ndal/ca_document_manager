// "What counts as NYA" (setup): words and error codes. No ids or codes are shown.
import { TimeoutError } from "@/lib/api";
import { describeSetupError } from "@/lib/setup";

export const NYA_WORDS = {
  title: "What counts as NYA",
  lead: "RFIs and submittals count as NYA's when any of these is assigned, a co-reviewer, ball in court, manager or reviewer.",
  login: (name) => `This project's ACC login: ${name} (always counts)`,
  noPicks: "None yet. Add NYA's company to include everyone at NYA.",
  noPeople: "No one besides the ACC login yet.",
  unnamed: (kind) => (kind === "company" ? "Unnamed company" : "Unnamed role"),
  takenOut: (day) => (day ? `Taken out ${dayInWords(day)}` : "Taken out"),
  applied: "Saved. RFIs and submittals are being sorted again.",
  sticky: "RFIs and submittals that start counting as NYA's stay listed even if you change this later.",
  answersLabel: "Count answers by any NYA person as NYA's answer",
  answersHelp:
    "Their responses in ACC set Responded by NYA and take a co-reviewer RFI out of With NYA now. Off: only the connected ACC account's answers count.",
  answersOn: "Answers by any NYA person will count",
  answersOff: "Only the connected account's answers will count",
  ruleNotUsed: "Your Received-by rule doesn't use NYA's people, so RFIs won't change.",
};

const CODES = {
  sync_running: "A sync is running. Try again in a minute.",
  preview_stale: "Something changed since this preview. Review the changes again.",
  stale_settings: "Someone else changed this setting. Reload to see it.",
  bad_settings: "This setting can't be saved as it is.",
  moved_to_shared: "This setting has moved to \"What counts as NYA\" in Project setup. Reload the page to use it.",
  received_rule_invalid: "The Received-by rule can't be used right now, so the preview can't run.",
};

export function describeNyaError(err) {
  const code = err?.body?.error;
  if (code && CODES[code]) return CODES[code];
  if (err instanceof TimeoutError) return "This took too long. Try again.";
  return describeSetupError(err, "Couldn't load this. Try again.");
}

export const isPreviewStale = (err) => err?.body?.error === "preview_stale";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-12-09" -> "Dec 9, 2026" (read as a calendar day, no time zone shift). */
export function dayInWords(day) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(day || ""));
  if (!m || !MONTHS[Number(m[2]) - 1]) return String(day || "");
  return `${MONTHS[Number(m[2]) - 1]} ${Number(m[3])}, ${m[1]}`;
}

export function todayIso() {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/** `answersByPeople` from a settings doc (kept only when true; absent = off). */
export const answersByPeopleOn = (doc) => doc?.answersByPeople === true;

/**
 * The preview's per-kind lines, in words. `answers` ("on" | "off" | null): the "answers by any
 * NYA person" switch changed in this edit -> one line saying what counts from now on.
 */
export function previewLines(preview, { answers = null } = {}) {
  const k = preview?.kinds || {};
  const lines = [];
  if (answers === "on") lines.push(NYA_WORDS.answersOn);
  if (answers === "off") lines.push(NYA_WORDS.answersOff);
  if (k.rfi) {
    lines.push(`Will start counting as NYA's: ${plural(k.rfi.newlyMarked, "RFI", "RFIs")}`);
    if (k.rfi.receivedChanged) lines.push(`Received by NYA changes on ${plural(k.rfi.receivedChanged, "RFI", "RFIs")}`);
  }
  if (k.submittal) {
    lines.push(`Will start counting as NYA's: ${plural(k.submittal.marked || 0, "submittal row", "submittal rows")}`);
    if (k.submittal.unmarked) lines.push(`Stop counting (a removed company or role): ${plural(k.submittal.unmarked, "submittal row", "submittal rows")}`);
    if (k.submittal.regrouped) lines.push(`Move between groups: ${plural(k.submittal.regrouped, "submittal row", "submittal rows")}`);
  }
  return lines;
}

/** A settings doc as JSON with object keys sorted, so key order (e.g. a switch turned off and on
 * again) never reads as a change; array order is kept (it is meaningful). */
export function stableDocJson(value) {
  const norm = (v) =>
    Array.isArray(v)
      ? v.map(norm)
      : v && typeof v === "object"
        ? Object.fromEntries(Object.keys(v).sort().map((k) => [k, norm(v[k])]))
        : v;
  return JSON.stringify(norm(value));
}
