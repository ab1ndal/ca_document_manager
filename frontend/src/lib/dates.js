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

export function formatDateTime(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "string" && DATE_ONLY.test(value)) return formatDate(value);
  const d = valid(value);
  if (!d) return String(value);
  return `${dateFmt.format(d)} ${timeFmt.format(d).replace(/\u202f/g, " ")} PT`;
}
