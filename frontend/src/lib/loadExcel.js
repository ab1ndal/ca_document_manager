// Loads the xlsx writer (`lib/excel.js`) on demand: its own chunk, outside the initial bundle.
export const loadExcel = () => import("./excel.js");
