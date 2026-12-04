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

// 13-digit epoch milliseconds (2001-2286) at midnight UTC: how ACC stores some date custom
// fields. Same rule as the server (`backend/fields.py:epoch_ms_date`): a number, never text,
// on a whole UTC day, so a 13-digit code or an ordinary large number is never shown as a date.
const EPOCH_MS_MIN = 1e12;
const EPOCH_MS_MAX = 1e13 - 1;
const MS_PER_DAY = 86_400_000;

/** "MM/DD/YYYY" of an epoch-milliseconds date value (its UTC day, like any date-only value), else "". */
function epochMsDay(value) {
  if (typeof value !== "number" || !Number.isInteger(value)) return "";
  if (value < EPOCH_MS_MIN || value > EPOCH_MS_MAX || value % MS_PER_DAY !== 0) return "";
  const d = new Date(value);
  const p2 = (n) => String(n).padStart(2, "0");
  return `${p2(d.getUTCMonth() + 1)}/${p2(d.getUTCDate())}/${d.getUTCFullYear()}`;
}

/**
 * A calendar date with no time of day (e.g. an RFI due date). ACC stores these as midnight UTC
 * ("2026-12-04T00:00:00.000Z"); converting to PT would show the previous day, so the UTC
 * calendar day is shown as-is.
 */
export function formatCalendarDate(value) {
  if (value === null || value === undefined || value === "") return "";
  const epoch = epochMsDay(value);
  if (epoch) return epoch;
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
