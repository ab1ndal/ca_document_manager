// src/components/ExportButton.jsx
import React, { useState } from "react";
import { Button } from "@/components/ui/button";
import { Download } from "lucide-react";
import { buildSheets } from "@/lib/exportSheets";
import { formatCalendarDate, formatDate, formatFileStamp } from "@/lib/dates";
import { statusLabel, userName } from "@/lib/labels";

const toTime = (v) => {
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? 0 : d.getTime();
};

const bestTime = (obj) => Math.max(toTime(obj?.updatedAt), toTime(obj?.createdAt));

function makeFormatter(userMap) {
  const formatResponsesForExport = (arr) => {
    if (!Array.isArray(arr) || arr.length === 0) return "-";
    const sorted = [...arr].sort((a, b) => bestTime(b) - bestTime(a));
    const lines = sorted.map((item) => {
      const timeRaw = item.updatedAt || item.createdAt;
      const time = timeRaw ? formatDate(timeRaw) : "";
      const createdBy = item.createdBy || "";
      const name = userName(createdBy, userMap);
      const status = statusLabel(item.status);
      const text = item.text || "";
      return `${time ? `[${time}] ` : ""}${status ? `(${status}) ` : ""}${name ? `${name}: ` : ""}${text}`.trim();
    });
    return lines.join("\n\n");
  };

  // Used for every sheet (Included, Needs review, About), so values look the same everywhere.
  return function formatCellForExport(value, fieldType) {
    if (value === undefined || value === null || value === "") return "-";

    const t = String(fieldType || "string").toLowerCase();

    if (t === "date") return formatCalendarDate(value);
    if (t === "datetime") return formatDate(value);
    if (t === "userid") return userName(value, userMap);
    if (t === "boolean") return value ? "Yes" : "No";
    if (t === "number" || t === "int") return String(Number(value));
    if (t === "array[object]") return formatResponsesForExport(value);
    return String(value);
  };
}

const safeName = (s) => String(s || "view").replace(/[^A-Za-z0-9_-]+/g, "_");

/**
 * Excel export of the current view: "Included", "Needs review" (if any) and "About".
 * data: the view response; meta: {view, q}.
 */
const ExportButton = ({ data, fields, userMap, meta, onToast }) => {
  const [busy, setBusy] = useState(false);
  const items = data?.items || [];
  const review = data?.review || [];
  const enabled = items.length > 0 || review.length > 0;

  const handleExport = async () => {
    if (!enabled) return;
    setBusy(true);
    try {
      // Loaded on demand: keeps ExcelJS out of the initial bundle.
      const { default: ExcelJS } = await import("exceljs");
      const formatCellForExport = makeFormatter(userMap);
      const exportedAt = new Date();
      const sheets = buildSheets(data, fields, { ...meta, exportedAt });

      const wb = new ExcelJS.Workbook();
      wb.creator = "CA Document Manager";
      wb.created = exportedAt;

      for (const sheet of sheets) {
        const ws = wb.addWorksheet(sheet.name, { views: [{ state: "frozen", ySplit: 1 }] });
        const cells = sheet.rows.map((row) => {
          const values = {};
          for (const c of sheet.columns) values[c.key] = formatCellForExport(row?.[c.key], c.type);
          return values;
        });

        ws.columns = sheet.columns.map((c) => {
          let maxLen = String(c.header || "").length;
          for (const v of cells.slice(0, 50)) {
            maxLen = Math.max(maxLen, String(v[c.key]).split("\n")[0].length);
          }
          return {
            header: c.header,
            key: c.key,
            width: Math.min(Math.max(maxLen + 2, 12), 60),
            style: { alignment: { wrapText: true, vertical: "top" } },
          };
        });

        const headerRow = ws.getRow(1);
        headerRow.font = { bold: true };
        headerRow.alignment = { vertical: "middle" };
        headerRow.height = 20;

        for (const values of cells) ws.addRow(values);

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

      const filename = `RFI_Export_${safeName(meta?.view)}_${formatFileStamp(exportedAt)}.xlsx`;
      const buffer = await wb.xlsx.writeBuffer();
      const blob = new Blob([buffer], {
        type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      });

      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      console.error("Excel export failed:", err);
      onToast?.("Couldn't create the Excel file — please try again.", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Button
      variant="secondary"
      className="shadow-sm gap-2"
      onClick={handleExport}
      disabled={!enabled || busy}
      title={enabled ? "Download this view as an Excel workbook" : "Nothing to export in this view"}
    >
      <Download className="h-4 w-4" />
      {busy ? "Exporting…" : "Export Excel"}
    </Button>
  );
};

export default ExportButton;
