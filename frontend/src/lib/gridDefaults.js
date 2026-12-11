/**
 * Narrowest widths of the item table's stretching (flex) columns: they fill spare room, but never
 * shrink below these; when the columns don't fit, the grid scrolls sideways instead of squeezing
 * them (no sizeColumnsToFit / fit-grid sizing, horizontal scroll left on).
 */
export const MIN_COL_WIDTH = { text: 180, person: 190, wide: 280, widest: 400 };

/** Every column's AG Grid defaults in the item table (RFITable). */
export const DEFAULT_COL_DEF = {
  minWidth: 100,
  sortable: true,
  resizable: true,
  filter: true,
  wrapText: true,
  autoHeight: true,
  // a header too long for its column wraps (at most 3 lines, then an ellipsis: index.css) and
  // the header row grows to the tallest one; resizing re-measures it
  wrapHeaderText: true,
  autoHeaderHeight: true,
  cellStyle: { wordBreak: 'normal', lineHeight: '1.5', paddingTop: '8px', paddingBottom: '8px', textAlign: 'left', whiteSpace: 'pre-wrap' },
};

// ------------------------------------------------------------------ header room
// A header wraps between words only (index.css): each column is at least as wide as its
// header's longest word, so no word is ever split or cut.

/**
 * The header font until a real header has been read (`headerFontOf`): the app's font (index.css
 * `:root`, Manrope) at AG Grid's header size and weight.
 */
export const HEADER_FONT = '500 14px "Manrope", "Segoe UI", system-ui, -apple-system, sans-serif';
/** A header's room besides its text: 16 px padding each side, the sort and filter / menu icons. */
export const HEADER_CHROME_PX = 84;
/** Room for the marks beside some header names: the NYA badge (+ pencil), "Name missing". */
export const HEADER_MARK_PX = { nya: 64, unnamed: 104 };

/** The words of a header (split on whitespace). */
export const headerWords = (text) => String(text ?? "").split(/\s+/).filter(Boolean);

/** The narrowest width that keeps every word of `header` whole: its longest word + chrome + `extra`. */
export function headerMinWidth(header, measure, extra = 0) {
  const longest = Math.max(0, ...headerWords(header).map((w) => measure(w)));
  return Math.ceil(longest + HEADER_CHROME_PX + extra);
}

/** `col` with its minWidth (and a fixed width) raised to fit its header's longest word. */
export function withHeaderRoom(col, measure, extra = 0) {
  const minWidth = Math.max(col.minWidth ?? DEFAULT_COL_DEF.minWidth, headerMinWidth(col.headerName, measure, extra));
  return { ...col, minWidth, ...(col.width != null ? { width: Math.max(col.width, minWidth) } : {}) };
}

/** The canvas font of a rendered element (e.g. a grid header's text), from its computed style. */
export function headerFontOf(el) {
  const cs = getComputedStyle(el);
  return [cs.fontStyle, cs.fontWeight, cs.fontSize, cs.fontFamily].filter((p) => p && p !== "normal").join(" ");
}

const measurers = new Map(); // font -> measure
/**
 * measure(text) -> its width in px in `font` (the header's real font once read): canvas
 * `measureText` (OffscreenCanvas). Only where there is no canvas at all (jsdom tests) an estimate
 * of 0.6 em per character stands in.
 */
export function headerTextMeasure(font = HEADER_FONT) {
  if (measurers.has(font)) return measurers.get(font);
  let ctx = null;
  try {
    ctx = typeof OffscreenCanvas === "function" ? new OffscreenCanvas(1, 1).getContext("2d") : null;
  } catch {
    ctx = null; // no canvas: the estimate below
  }
  let measure;
  if (ctx) {
    ctx.font = font;
    measure = (text) => ctx.measureText(text).width;
  } else {
    measure = (text) => String(text).length * 14 * 0.6;
  }
  measurers.set(font, measure);
  return measure;
}
