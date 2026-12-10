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
