const TZ = "America/Los_Angeles";
const DATE_ONLY = /^(\d{4})-(\d{2})-(\d{2})$/;

const dateFmt = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit",
});
const timeFmt = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ, hour: "numeric", minute: "2-digit", hour12: true,
});

const valid = (value) => {
  if (value === null || value === undefined || value === "") return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d;
};

export function formatDate(value) {
  if (value === null || value === undefined) return "";
  const m = typeof value === "string" ? DATE_ONLY.exec(value) : null;
  if (m) return `${m[2]}/${m[3]}/${m[1]}`;
  const d = valid(value);
  return d ? dateFmt.format(d) : String(value);
}

/**
 * A calendar date with no time of day (e.g. an RFI due date). ACC stores these as midnight UTC
 * ("2026-12-04T00:00:00.000Z"); converting to PT would show the previous day, so the UTC
 * calendar day is shown as-is.
 */
export function formatCalendarDate(value) {
  if (value === null || value === undefined || value === "") return "";
  const m = typeof value === "string" ? /^(\d{4})-(\d{2})-(\d{2})/.exec(value) : null;
  if (m && valid(value)) return `${m[2]}/${m[3]}/${m[1]}`;
  if (m && DATE_ONLY.test(value)) return `${m[2]}/${m[3]}/${m[1]}`;
  return String(value);
}

export function formatDateTime(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "string" && DATE_ONLY.test(value)) return formatDate(value);
  const d = valid(value);
  if (!d) return String(value);
  return `${dateFmt.format(d)} ${timeFmt.format(d).replace(/\u202f/g, " ")} PT`;
}

const shortFmt = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ, month: "short", day: "numeric", hour: "numeric", minute: "2-digit", hour12: true,
});

/** A moment in Pacific Time, short: "Nov 30 1:10 PM"; "" when missing or invalid. */
export function formatShortDateTime(value) {
  const d = valid(value);
  if (!d) return "";
  const p = Object.fromEntries(shortFmt.formatToParts(d).map((x) => [x.type, x.value]));
  return `${p.month} ${p.day} ${p.hour}:${p.minute} ${p.dayPeriod}`;
}

const stampFmt = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});

/** File-name-safe Pacific timestamp: "YYYY-MM-DD_HH-MM". */
export function formatFileStamp(value = new Date()) {
  const d = valid(value) ?? new Date();
  const p = Object.fromEntries(stampFmt.formatToParts(d).map((x) => [x.type, x.value]));
  return `${p.year}-${p.month}-${p.day}_${p.hour}-${p.minute}`;
}
