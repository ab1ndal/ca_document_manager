/** Words of Project setup -> Log formats. */
export const LOAD_FAILED = "Couldn't load the log formats.";
export const SAVE_FAILED = "The log formats weren't saved. Try again.";
export const OFF_WARNING = "Views keep their NYA columns; only the export and the add action go away.";
export const helpText = (name) =>
  `Turns on Export for ${name} and the action that adds its columns to a view. Existing NYA columns and values are never changed.`;
// a submittal layout: its due dates come from the project's NYA review time, not from here
export const BUSINESS_DAYS_NOTE = "Due dates use the project's NYA review time (Document types).";

/** A day count as typed (the NYA review time): a whole number 1-90, else null. */
export function parseReviewDays(text) {
  const s = String(text ?? "").trim();
  if (!/^\d+$/.test(s)) return null;
  const n = Number(s);
  return n >= 1 && n <= 90 ? n : null;
}
