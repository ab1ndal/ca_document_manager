// The "Export Excel" workbook of a view (Included, Needs review, About), built in the browser.
// NYA columns are written as the table shows them (labels, Yes/No, never an id); NYA dates as
// real Excel dates, so they sort and filter as dates.
import { makeExportFormatter } from "./cellFormat.js";
import { buildSheets } from "./exportSheets.js";
import { baseType, formatInternalForExport } from "./internalColumns.js";
import { columnKeys, rowsRequestUrl } from "./views.js";

export const NYA_DATE_FORMAT = "mm/dd/yyyy";

/** The NYA keys whose loaded value is a cut Notes preview (`_internalTrunc`), in first-seen order. */
export function cutNotesKeys(data) {
  const keys = new Set();
  for (const r of [...(data?.items || []), ...(data?.review || [])]) {
    for (const k of Array.isArray(r?._internalTrunc) ? r._internalTrunc : []) keys.add(k);
  }
  return [...keys];
}

/**
 * The data to export: the loaded view data, unless some NYA Notes are cut previews; then the
 * same rows (view, search, columns, group) read again with whole Notes (`nyaFull=true`). A failed
 * read rejects: the export never writes cut text.
 */
export async function fullNotesData(api, data, fields, meta, group, opts) {
  if (!cutNotesKeys(data).length) return data;
  const url = rowsRequestUrl({ view: meta?.viewId, q: meta?.q, fieldKeys: columnKeys(fields), group });
  return api.get(`${url}${url.includes("?") ? "&" : "?"}nyaFull=true`, opts);
}

/** Excel value of one cell of a sheet column. */
function cellValue(c, row, formatCellForExport, people) {
  const nya = baseType(c.type);
  if (nya) return formatInternalForExport(c.internal ?? { type: nya }, row?.[c.key], people);
  return formatCellForExport(row?.[c.key], c.type);
}

const textWidth = (v) => (v instanceof Date ? 10 : String(v).split("\n")[0].length);

export function buildViewWorkbook(ExcelJS, data, fields, lookups, meta, exportedAt) {
  const formatCellForExport = makeExportFormatter(lookups);
  // Person cells: labels from the view's `internalPeople` (Name (INI), no status marker)
  const people = { ...(lookups?.internalPeople || {}), ...(data?.internalPeople || {}) };
  const sheets = buildSheets(data, fields, { ...meta, exportedAt });
  const wb = new ExcelJS.Workbook();
  wb.creator = "CA Document Manager";
  wb.created = exportedAt;

  for (const sheet of sheets) {
    const ws = wb.addWorksheet(sheet.name, { views: [{ state: "frozen", ySplit: 1 }] });
    const cells = sheet.rows.map((row) => {
      const values = {};
      for (const c of sheet.columns) values[c.key] = cellValue(c, row, formatCellForExport, people);
      return values;
    });

    ws.columns = sheet.columns.map((c) => {
      let maxLen = String(c.header || "").length;
      for (const v of cells.slice(0, 50)) maxLen = Math.max(maxLen, textWidth(v[c.key]));
      return {
        header: c.header,
        key: c.key,
        width: Math.min(Math.max(maxLen + 2, 12), 60),
        style: { alignment: { wrapText: true, vertical: "top" } },
      };
    });

    const headerRow = ws.getRow(1);
    headerRow.font = { bold: true };
    sheet.columns.forEach((c, i) => {
      if (c.note) headerRow.getCell(i + 1).note = c.note;
    });
    headerRow.alignment = { vertical: "middle" };
    headerRow.height = 20;

    // A column with `fillKey` colours its own cell only, from the row's fill (ARGB) when set.
    const fillCols = sheet.columns.filter((c) => c.fillKey);
    cells.forEach((values, i) => {
      const added = ws.addRow(values);
      for (const c of fillCols) {
        const argb = sheet.rows[i]?.[c.fillKey];
        if (argb && values[c.key]) {
          added.getCell(c.key).fill = { type: "pattern", pattern: "solid", fgColor: { argb } };
        }
      }
      for (const c of sheet.columns) {
        if (values[c.key] instanceof Date) added.getCell(c.key).numFmt = NYA_DATE_FORMAT;
      }
    });

    ws.eachRow((row, rowNumber) => {
      row.eachCell((cell) => {
        cell.alignment = { wrapText: true, vertical: "top" };
      });
      if (rowNumber > 1) row.height = 18;
    });

    headerRow.eachCell((cell) => {
      cell.border = { bottom: { style: "thin", color: { argb: "FFE2E8F0" } } };
      cell.fill = { type: "pattern", pattern: "solid", fgColor: { argb: "FFF8FAFC" } };
    });
  }
  return wb;
}
