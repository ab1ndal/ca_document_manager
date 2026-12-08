// The xlsx writer every export uses, loaded on demand (`loadExcel()`): keeps it out of the
// initial bundle. Builders take the module and call `new Excel.Workbook()`.
import ExcelJS from "exceljs";

export const Workbook = ExcelJS.Workbook;
