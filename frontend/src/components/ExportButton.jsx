// src/components/ExportButton.jsx
import React, { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ChevronDown, Download } from "lucide-react";
import { buildSheets, exportFileName } from "@/lib/exportSheets";
import { formatFileStamp } from "@/lib/dates";
import { makeExportFormatter } from "@/lib/cellFormat";
import { exportInc3Log as runInc3LogExport } from "@/lib/inc3LogExport";
import { exportGroupLabel } from "@/lib/viewGroups";
import { auditExport } from "@/lib/api";

function download(buffer, filename) {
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
}

function viewWorkbook(ExcelJS, data, fields, lookups, meta, exportedAt) {
  const formatCellForExport = makeExportFormatter(lookups);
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

/**
 * Export menu for the current view: the full Excel workbook ("Included", "Needs review",
 * "About") and the "INC 3 log" sheet (master-sheet columns, derived on the server).
 * data: the view response; meta: {view, q, viewId} (`view` = the shown name; rows by `viewId`).
 * group: the shown group: both exports follow it and
 * name it (file name, and "Show" in About / the INC 3 log's subject).
 * A disclosure (button + list of buttons, Tab moves through them), not an ARIA menu: Escape and
 * choosing an export return focus to the Export button. While an export runs the button stays
 * focusable (aria-disabled), so focus is never dropped to the page. `fieldsWarning`: said (a
 * warning toast) after the Excel export when columns had to be left out (no field catalog).
 */
const ExportButton = ({ data, fields, lookups, meta, group = null, api, onToast, fieldsWarning = "" }) => {
  const [busy, setBusy] = useState(null); // null | "view" | "inc3"
  const [open, setOpen] = useState(false);
  const menuRef = useRef(null);
  const triggerRef = useRef(null);
  const listId = useId();
  const items = data?.items || [];
  const review = data?.review || [];
  const enabled = items.length > 0 || review.length > 0;

  useEffect(() => {
    if (!open) return undefined;
    const onDoc = (e) => {
      if (menuRef.current && !menuRef.current.contains(e.target)) setOpen(false);
    };
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      const inside = menuRef.current?.contains(document.activeElement);
      setOpen(false);
      if (inside) triggerRef.current?.focus();
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // Close the list and put focus back on the Export button (the chosen item is about to go).
  const closeToTrigger = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };

  const exportView = async () => {
    closeToTrigger();
    if (!enabled) return;
    setBusy("view");
    try {
      // Loaded on demand: keeps ExcelJS out of the initial bundle.
      const { default: ExcelJS } = await import("exceljs");
      const exportedAt = new Date();
      const wb = viewWorkbook(ExcelJS, data, fields, lookups, { ...meta, group }, exportedAt);
      download(await wb.xlsx.writeBuffer(), exportFileName("RFI_Export", meta?.view, group, formatFileStamp(exportedAt)));
      auditExport(api, { kind: "excel", view: meta?.view, group, rows: items.length + review.length });
      if (fieldsWarning) onToast?.(fieldsWarning, "warning"); // loud: columns are missing
    } catch (err) {
      console.error("Excel export failed:", err);
      onToast?.("Couldn't create the Excel file — please try again.", "error");
    } finally {
      setBusy(null);
    }
  };

  // Rows come from a fresh view request with the server-derived `inc3Log` field (bounded wait).
  const exportInc3Log = async () => {
    closeToTrigger();
    if (!items.length || !api) return;
    setBusy("inc3");
    try {
      const n = await runInc3LogExport({
        api, data, meta, group, loadExcel: () => import("exceljs"), save: download,
        // a field the log reads is missing in this project: say which columns are blank
        warn: (message) => onToast?.(message, "warning"),
      });
      if (n) auditExport(api, { kind: "inc3_log", view: meta?.view, group, rows: n });
      if (!n) {
        const where = group ? exportGroupLabel(group) : "this view";
        onToast?.(`Nothing to export for the INC 3 log in ${where}.`, "info");
      }
    } catch (err) {
      console.error("INC 3 log export failed:", err);
      onToast?.("Couldn't create the INC 3 log file — please try again.", "error");
    } finally {
      setBusy(null);
    }
  };

  const itemClass =
    "w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-slate-100 focus-visible:bg-slate-100 focus-visible:outline-none disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div className="relative" ref={menuRef}>
      <Button
        ref={triggerRef}
        variant="secondary"
        size="sm"
        className="shadow-sm gap-2 aria-disabled:cursor-wait aria-disabled:opacity-50"
        onClick={() => {
          if (!busy) setOpen((o) => !o);
        }}
        disabled={!enabled}
        aria-disabled={busy ? true : undefined}
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        title={enabled ? "Download this view as Excel" : "Nothing to export in this view"}
      >
        <Download className="h-4 w-4" aria-hidden="true" />
        {busy === "view" ? "Exporting…" : busy === "inc3" ? "Preparing INC 3 log…" : "Export"}
        <ChevronDown className="h-4 w-4" aria-hidden="true" />
      </Button>
      {open ? (
        <div id={listId} className="absolute right-0 z-20 mt-1 w-64 rounded-xl border border-slate-200 bg-white p-1 shadow-lg">
          <button type="button" className={itemClass} onClick={exportView}>
            Export Excel
            <span className="block text-xs text-slate-500">This view, with Needs review and About</span>
          </button>
          <button
            type="button"
            className={itemClass}
            onClick={exportInc3Log}
            disabled={!items.length || !api}
          >
            Export for INC 3 log
            <span className="block text-xs text-slate-500">Master-sheet columns, ready to paste</span>
          </button>
        </div>
      ) : null}
    </div>
  );
};

export default ExportButton;
