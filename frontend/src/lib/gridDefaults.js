/** Every column's AG Grid defaults in the item table (RFITable). */
export const DEFAULT_COL_DEF = {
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
