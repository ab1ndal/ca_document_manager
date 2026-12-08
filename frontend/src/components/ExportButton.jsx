// src/components/ExportButton.jsx
import React, { useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { ChevronDown, Download } from "lucide-react";
import { HIGHLIGHTED_EXPORT_LINE, exportFileName, highlightedOnly } from "@/lib/exportSheets";
import { buildViewWorkbook, fullNotesData } from "@/lib/exportWorkbook";
import { formatFileStamp } from "@/lib/dates";
import { exportInc3Log as runInc3LogExport } from "@/lib/inc3LogExport";
import { exportSubmittalLog } from "@/lib/submittalLogExport";
import { useItemKind } from "@/hooks/useItemKind";
import { DEFAULT_KIND } from "@/lib/itemKinds";
import { exportGroupLabel } from "@/lib/viewGroups";
import { auditExport, viewLogLayouts } from "@/lib/api";
import { downloadXlsx } from "@/lib/download";

const FULL_NOTES_TIMEOUT_MS = 30000;
const LAYOUTS_TIMEOUT_MS = 8000;
// the item an older server (no log layouts) still gets on RFI views: the INC 3 log, team
// columns blank (other kinds never had a log export before log layouts)
const FALLBACK_LAYOUTS = [null];
const NO_LAYOUTS = [];

const download = downloadXlsx;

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
 * `highlightFilter` ({keys, names} or null): the table shows only highlighted rows; the Excel
 * export then writes only those (both sheets) and says so in About and in the file name.
 */
const ExportButton = ({
  data,
  fields,
  lookups,
  meta,
  group = null,
  api,
  onToast,
  fieldsWarning = "",
  onBeforeExport,
  nyaColumns = null,
  highlightFilter = null,
}) => {
  const ui = useItemKind();
  const isRfi = ui.kind === DEFAULT_KIND;
  const [busy, setBusy] = useState(null); // null | "view" | the log layout's name
  const [open, setOpen] = useState(false);
  // The view's log layouts (one export item each), read when the list opens; null = older
  // server (today's INC 3 item), "error" = couldn't be read (said in the list, read again next open).
  const [layouts, setLayouts] = useState({ viewId: null, list: undefined });
  // the latest rows: an export reads them after the outstanding saves settled
  const dataRef = useRef(data);
  useEffect(() => {
    dataRef.current = data;
  });
  // Wait for outstanding NYA saves; a message = unresolved ones (said loudly, nothing exported).
  const ready = async () => {
    const blocked = await onBeforeExport?.();
    if (typeof blocked === "string" && blocked) {
      onToast?.(blocked, "error");
      return false;
    }
    return true;
  };
  const viewId = meta?.viewId;
  // Read on menu open / view change, or on an explicit Retry (`reload`); a failure waits for one
  // of those, never retries by itself.
  const [reload, setReload] = useState(0);
  const layoutsRef = useRef(layouts);
  useEffect(() => {
    layoutsRef.current = layouts;
  });
  useEffect(() => {
    if (!open || !api || !viewId) return undefined;
    const cur = layoutsRef.current;
    if (cur.viewId === viewId && cur.list !== undefined && (cur.list !== "error" || cur.reload === reload)) return undefined;
    let alive = true;
    viewLogLayouts(api, viewId, { timeoutMs: LAYOUTS_TIMEOUT_MS }).then(
      (list) => alive && setLayouts({ viewId, list, reload }),
      () => alive && setLayouts({ viewId, list: "error", reload })
    );
    return () => {
      alive = false;
    };
  }, [open, api, viewId, reload]);
  const retryLayouts = () => {
    setLayouts((l) => ({ ...l, list: undefined }));
    setReload((n) => n + 1);
  };
  const shownLayouts = layouts.viewId === viewId ? layouts.list : undefined;
  const menuRef = useRef(null);
  const triggerRef = useRef(null);
  const listId = useId();
  const items = data?.items || [];
  const review = data?.review || [];
  const enabled = items.length > 0 || review.length > 0;
  const filterKeys = Array.isArray(highlightFilter?.keys) ? highlightFilter.keys : [];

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
      if (!(await ready())) return;
      const data = dataRef.current;
      // Loaded on demand: keeps ExcelJS out of the initial bundle.
      const { default: ExcelJS } = await import("exceljs");
      // NYA Notes come cut to a preview in the table: the file gets the whole text.
      const full = api ? await fullNotesData(api, data, fields, meta, group, { timeoutMs: FULL_NOTES_TIMEOUT_MS }) : data;
      const filtered = filterKeys.length > 0;
      const rows = filtered ? highlightedOnly(full, filterKeys) : full;
      const exportedAt = new Date();
      const sheetMeta = { ...meta, group, kind: ui.kind, ...(filtered ? { highlights: highlightFilter.names || [] } : {}) };
      const wb = buildViewWorkbook(ExcelJS, rows, fields, lookups, sheetMeta, exportedAt);
      const fileName = exportFileName(ui.filePrefix, meta?.view, group, formatFileStamp(exportedAt), { highlighted: filtered });
      download(await wb.xlsx.writeBuffer(), fileName);
      auditExport(api, { kind: "excel", view: meta?.view, group, rows: (rows?.items?.length || 0) + (rows?.review?.length || 0), itemKind: ui.kind });
      if (fieldsWarning) onToast?.(fieldsWarning, "warning"); // loud: columns are missing
    } catch (err) {
      console.error("Excel export failed:", err);
      onToast?.("Couldn't create the Excel file — please try again.", "error");
    } finally {
      setBusy(null);
    }
  };

  // Rows come from a fresh view request (RFIs: with the server-derived `inc3Log` field;
  // submittals: the row values the Submittals sheet reads), bounded wait.
  const exportInc3Log = async (layout) => {
    closeToTrigger();
    if (!items.length || !api) return;
    const name = layout?.name || "INC 3 log";
    setBusy(name);
    try {
      if (!(await ready())) return;
      const data = dataRef.current;
      if (!isRfi) {
        const n = await exportSubmittalLog({
          api, data, meta, group, layout, columns: nyaColumns, people: lookups?.internalPeople, loadExcel: () => import("exceljs"), save: download,
          warn: (message) => onToast?.(message, "warning"),
        });
        if (n) auditExport(api, { kind: "submittal_log", view: meta?.view, group, rows: n, itemKind: ui.kind });
        else onToast?.(`Nothing to export for the ${name} in ${group ? exportGroupLabel(group) : "this view"}.`, "info");
        return;
      }
      const n = await runInc3LogExport({
        api, data, meta, group, layout, columns: nyaColumns, people: lookups?.internalPeople, loadExcel: () => import("exceljs"), save: download,
        // a field the log reads is missing in this project: say which columns are blank
        warn: (message) => onToast?.(message, "warning"),
        // RFIs answered in several rounds (one row each) are named in the workbook and here
        notice: (message) => onToast?.(message, "info"),
      });
      if (n) auditExport(api, { kind: "inc3_log", view: meta?.view, group, rows: n });
      if (!n) {
        const where = group ? exportGroupLabel(group) : "this view";
        onToast?.(`Nothing to export for the ${name} in ${where}.`, "info");
      }
    } catch (err) {
      console.error(`${name} export failed:`, err);
      onToast?.(`Couldn't create the ${name} file — please try again.`, "error");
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
          void onBeforeExport?.(); // an open NYA editor commits before anything is exported
          if (busy) return;
          // opening again after a failed read reads again
          if (!open && layouts.list === "error") setReload((n) => n + 1);
          setOpen((o) => !o);
        }}
        disabled={!enabled}
        aria-disabled={busy ? true : undefined}
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        title={enabled ? "Download this view as Excel" : "Nothing to export in this view"}
      >
        <Download className="h-4 w-4" aria-hidden="true" />
        {busy === "view" ? "Exporting…" : busy ? `Preparing ${busy}…` : "Export"}
        <ChevronDown className="h-4 w-4" aria-hidden="true" />
      </Button>
      {open ? (
        <div id={listId} className="absolute right-0 z-20 mt-1 w-64 rounded-xl border border-slate-200 bg-white p-1 shadow-lg">
          <button type="button" className={itemClass} onClick={exportView}>
            Export Excel
            <span className="block text-xs text-slate-500">
              {filterKeys.length ? HIGHLIGHTED_EXPORT_LINE : "This view, with Needs review and About"}
            </span>
          </button>
          {shownLayouts === undefined && api && viewId ? (
            <p className="px-3 py-2 text-sm text-slate-500" role="status">
              Loading log exports…
            </p>
          ) : shownLayouts === "error" ? (
            <p className="px-3 py-2 text-sm text-amber-800" role="status">
              Log exports couldn&apos;t be loaded.{" "}
              <button type="button" className="font-medium underline underline-offset-2" onClick={retryLayouts}>
                Retry
              </button>
            </p>
          ) : (
            (shownLayouts === null || !api || !viewId ? (isRfi ? FALLBACK_LAYOUTS : NO_LAYOUTS) : shownLayouts).map((layout) => (
              <button
                key={layout?.id ?? "inc3"}
                type="button"
                className={itemClass}
                onClick={() => exportInc3Log(layout)}
                disabled={!items.length || !api}
              >
                Export for {layout?.name ?? "INC 3 log"}
                <span className="block text-xs text-slate-500">Master-sheet columns, ready to paste</span>
              </button>
            ))
          )}
        </div>
      ) : null}
    </div>
  );
};

export default ExportButton;
