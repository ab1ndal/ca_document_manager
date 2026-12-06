/** Words of Project setup -> Log formats. */
export const LOAD_FAILED = "Couldn't load the log formats.";
export const SAVE_FAILED = "The log formats weren't saved. Try again.";
export const OFF_WARNING = "Views keep their NYA columns; only the export and the add action go away.";
export const helpText = (name) =>
  `Turns on Export for ${name} and the action that adds its columns to a view. Existing NYA columns and values are never changed.`;
export const REVIEW_DAYS_LABEL = "Review days";
export const REVIEW_DAYS_INVALID = "Enter a whole number of days from 1 to 90.";
export const reviewDaysHelp = (n) => `The log's Due (+${n} days) column: Rec'd plus ${n} days, OVERDUE when not returned by then.`;

/** A review-days entry as typed: a whole number 1-90, else null. */
export function parseReviewDays(text) {
  const s = String(text ?? "").trim();
  if (!/^\d+$/.test(s)) return null;
  const n = Number(s);
  return n >= 1 && n <= 90 ? n : null;
}
