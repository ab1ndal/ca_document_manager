// The xlsx writer every export uses (`@cj-tech-master/excelts`, exceljs-compatible), loaded on
// demand through `loadExcel()`: keeps it out of the initial bundle. Builders take this module
// and call `new Excel.Workbook()`. Only `Workbook` is re-exported so the bundle tree-shakes the
// rest of the toolkit (PDF, Word, CSV...).
export { Workbook } from "@cj-tech-master/excelts";
