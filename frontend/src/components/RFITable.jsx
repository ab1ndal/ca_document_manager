import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AllCommunityModule, ModuleRegistry, themeQuartz } from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { Button } from "@/components/ui/button";
import { Badge, NewStateBadge } from "@/components/Badges";
import { formatDate, formatDateTime } from "@/lib/dates";
import { statusLabel, userName } from "@/lib/labels";
import { formatCell } from "@/lib/cellFormat";
import { makeFieldComparator, makeTextComparator } from "@/lib/sortCompare";
import { NAME_MISSING, NAME_MISSING_HINT, columnHeader } from "@/lib/fieldCatalog";
import { activeFlagDefs, flagChip, rowFlagDefs, topFlagDef } from "@/lib/flags";
import { paletteEntry } from "@/lib/highlightPalette";
import { downloadErrorText, fetchRfiZip, isBusyError, saveBlob } from "@/lib/attachments";
import { sameInternalValue } from "@/lib/internalColumns";
import { BACK_PILL, EDIT_HELP, backTip } from "@/lib/internalEditing";
import { cutEditable, fromEditor, internalColumn, internalEditable } from "@/components/internal/internalColumnDef";

ModuleRegistry.registerModules([AllCommunityModule]);
const STATUS_KEYS = new Set(["status", "previousStatus"]);

// Row tints by RFI status; the legend uses the same Tailwind colours (emerald-50 / amber-50).
const ROW_TINT = {
  open: { background: "#ecfdf5" },
  openrev1: { background: "#fffbeb" },
  openrev2: { background: "#fffbeb" },
};

const fieldType = (field) => String(field?.type || "string").toLowerCase();
const isDateType = (t) => t === "date" || t === "datetime";
const isEmpty = (v) => v === undefined || v === null || v === "";

const CLAMP = { 2: "line-clamp-2", 4: "line-clamp-4" };

/**
 * Plain value cell. `clamp` limits long text to N lines (full text on hover); `tooltip`
 * returns hover text for the raw value (e.g. the full PT date-time behind a date).
 */
const TextCell = ({ value, valueFormatted, clamp, tooltip }) => {
  const text = valueFormatted ?? (isEmpty(value) ? "-" : String(value));
  const hover = tooltip ? tooltip(value) : clamp ? text : "";
  const title = hover && (clamp || hover !== text) && text !== "-" ? hover : undefined;
  return (
    <div className={clamp ? CLAMP[clamp] : undefined} title={title}>
      {text}
    </div>
  );
};

/**
 * The RFI number, plus a "Back with NYA" pill (in words, never colour alone) when the RFI is a
 * new round of one NYA answered before (`_backWithNya` = the date it came back).
 */
export const RfiNumberCell = (props) => {
  const back = props.data?._backWithNya;
  return (
    <div>
      <TextCell {...props} />
      {back ? (
        <span
          className="mt-1 inline-block whitespace-nowrap rounded-full border border-violet-300 bg-violet-50 px-1.5 py-px text-[11px] font-semibold leading-4 text-violet-900"
          title={backTip(formatDate(back))}
        >
          {BACK_PILL}
        </span>
      ) : null}
    </div>
  );
};

// Every file of the RFI as one zip (the server resolves the folder from the RFI id).
export const DownloadCell = (props) => {
  const hasFolder = !!props.value; // virtualFolderUrn: only tells whether there is a folder
  const rfiId = props.data?.id;
  const number = props.data?.customIdentifier || "";
  const customIdentifier = number || "RFI";
  const { api, onToast, canDownload } = props.context || {};
  const [loading, setLoading] = useState(false);

  if (!hasFolder || !rfiId || !canDownload) return <span>-</span>;

  const handleDownload = async () => {
    try {
      setLoading(true);
      saveBlob(await fetchRfiZip(api, { rfiId }), `${customIdentifier}.zip`);
    } catch (e) {
      // busy is temporary: a warning that says when to retry, not an error
      onToast?.(downloadErrorText(e, number), isBusyError(e) ? "warning" : "error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      onClick={handleDownload}
      disabled={loading}
      aria-label={`Download all attachments of RFI ${customIdentifier} as a zip`}
    >
      {loading ? "Preparing…" : "Download all"}
    </Button>
  );
};

const NewStateCell = (props) => <NewStateBadge state={props.data?.newState} />;

const FlagsCell = (props) => {
  const chips = rowFlagDefs(props.data, props.context?.flagDefs).map(flagChip);
  if (!chips.length) return null;
  return (
    <div className="flex flex-wrap gap-1 py-0.5">
      {chips.map(({ key, name, color }) => (
        <span
          key={key}
          title={`Highlight: ${name}`}
          aria-label={`Highlight: ${name}`}
          style={{ background: color.chip.bg, color: color.chip.text, borderColor: color.chip.border }}
          className="inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-left text-xs font-semibold leading-tight"
        >
          <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full" style={{ background: color.marker }} />
          {name}
        </span>
      ))}
    </div>
  );
};


const toTime = (v) => {
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? 0 : d.getTime();
};
const bestTime = (obj) => Math.max(toTime(obj?.updatedAt), toTime(obj?.createdAt));

const ResponsesCell = (props) => {
  const { value, context } = props;
  const people = context?.lookups?.people;
  const [expanded, setExpanded] = useState(false);

  if (!Array.isArray(value) || value.length === 0) return <span>-</span>;

  const sorted = [...value].sort((a, b) => bestTime(b) - bestTime(a));
  const shown = expanded ? sorted : sorted.slice(0, 2);
  const canExpand = sorted.length > 2 || sorted.some((r) => String(r.text || "").length > 180);

  return (
    <div className="space-y-2">
      {shown.map((item, idx) => {
        const at = item.updatedAt || item.createdAt;
        const status = statusLabel(item.status);
        const name = userName(item.createdBy, people);
        return (
          <div key={item.id ?? idx}>
            <p className="text-xs text-slate-500">
              {at ? <span title={formatDateTime(at)}>{formatDate(at)}</span> : null}
              {at && (name || status) ? " · " : null}
              {name ? <span className="font-semibold text-slate-700">{name}</span> : null}
              {status ? ` (${status})` : null}
            </p>
            {/* Collapsed: 3 lines per response (full text on hover); "Show all" lifts the clamp. */}
            <p className={expanded ? undefined : "line-clamp-3"} title={expanded ? undefined : item.text || undefined}>
              {item.text || "-"}
            </p>
          </div>
        );
      })}

      {canExpand && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          className="rounded-sm text-xs font-semibold text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
          aria-expanded={expanded}
        >
          {expanded ? "Show less" : sorted.length > 2 ? `Show all ${sorted.length}` : "Show full text"}
        </button>
      )}
    </div>
  );
};

// Stable row identity: background reloads update rows in place (scroll/selection kept).
const getRowId = (p) => String(p.data.id);

const newStateText = (v) => (v === "new" ? "New" : v === "updated" ? "Updated" : "");

// A click opens the detail panel unless it was meant for a control inside the cell (Download,
// "Show all") or ended a text selection (cells allow copying text).
const isControlClick = (event) => !!event?.target?.closest?.("button, a, input, select, textarea, [role='button']");
const isSelectingText = () => !!window.getSelection?.()?.toString();

/** The grid's rows in display order (after its sort and column filters). */
function displayedRows(gridApi) {
  const rows = [];
  gridApi?.forEachNodeAfterFilterAndSort((n) => n.data && rows.push(n.data));
  return rows;
}

const passesBackFilter = (node) => !!node.data?._backWithNya;

const getRowStyle = (params) => ROW_TINT[String(params.data?.status || "").toLowerCase()];

const escapeHtml = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// Single-row selection keeps the row highlighted while reading across wide rows; no checkbox
// column (selection drives no action).
const ROW_SELECTION = { mode: 'singleRow', checkboxes: false, enableClickSelection: true };

const DEFAULT_COL_DEF = {
  sortable: true,
  resizable: true,
  filter: true,
  wrapText: true,
  autoHeight: true,
  cellStyle: { wordBreak: 'normal', lineHeight: '1.5', paddingTop: '8px', paddingBottom: '8px', textAlign: 'left', whiteSpace: 'pre-wrap' },
};

/** Header text of an unnamed field's column, with its "Name missing" mark (sort/filter stay AG Grid's). */
export function UnnamedHeader({ displayName }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <span className="truncate">{displayName}</span>
      <Badge className="border-amber-200 bg-amber-50 text-amber-800">{NAME_MISSING}</Badge>
    </span>
  );
}

/** Column sizing and rendering by field key/type: narrow fixed columns for short values. */
function fieldColumn(field, lookups, canEditInternal) {
  if (field.internal && !field.notLoaded) return internalColumn(field, canEditInternal);
  const key = field.key;
  const t = fieldType(field);
  const display = (v) => formatCell(v, field, lookups);

  const col = {
    field: key,
    headerName: columnHeader(field),
    flex: 1,
    minWidth: 140,
    valueFormatter: (p) => display(p.value),
    filterValueGetter: (p) => display(p.data?.[key]),
    // Sort by what the cell shows (names, not ids; dates by time; responses by latest time).
    comparator: makeFieldComparator(field, lookups),
    cellRenderer: TextCell,
  };
  if (field.unnamed) {
    // Loud, not silent: the column shows under its neutral label with a "Name missing" mark.
    col.headerTooltip = NAME_MISSING_HINT;
    col.headerComponentParams = { innerHeaderComponent: UnnamedHeader };
  }

  if (t === "array[object]") {
    return { ...col, valueFormatter: undefined, filterValueGetter: undefined, cellRenderer: ResponsesCell, flex: 3, minWidth: 380 };
  }
  if (key === "virtualFolderUrn") {
    return { ...col, valueFormatter: undefined, filterValueGetter: undefined, cellRenderer: DownloadCell, filter: false, flex: 0, width: 150 };
  }
  if (key === "customIdentifier") return { ...col, flex: 0, width: 130, pinned: "left", cellRenderer: RfiNumberCell };
  if (key === "title") return { ...col, flex: 2, minWidth: 260, cellRendererParams: { clamp: 2 } };
  if (key === "question") return { ...col, flex: 3, minWidth: 380, cellRendererParams: { clamp: 4 } };
  if (isDateType(t)) {
    // Dates show MM/DD/YYYY (PT); hover gives the full PT date-time for timestamps.
    return { ...col, flex: 0, width: 140, cellRendererParams: { tooltip: (v) => (isEmpty(v) || t === "date" ? "" : formatDateTime(v)) } };
  }
  if (STATUS_KEYS.has(key)) return { ...col, flex: 0, width: 150 };
  if (t === "number" || t === "int" || t === "boolean") return { ...col, flex: 0, width: 130 };
  if (t === "userid") return { ...col, minWidth: 170 };
  if (t === "userlist" || t === "locationlist") return { ...col, minWidth: 200 };
  return col;
}

const LEGEND = [
  { label: "Open", swatch: "border-emerald-300 bg-emerald-50" },
  { label: "Revision requested (Open Rev. 1/2)", swatch: "border-amber-300 bg-amber-50" },
];

const RFITable = ({
  data,
  fields,
  lookups,
  onGridReadyApi,
  api,
  onToast,
  canDownload = true,
  emptyMessage = "No RFIs in this list",
  flagDefs,
  onOpenRfi,
  canEditInternal = false,
  readOnlyInternal = false,
  lastChange,
  onEditInternal,
  onRetryInternal,
  onEditCut,
  backOnly = false,
}) => {
  const [gridApi, setGridApi] = useState(null);
  // "Back with NYA" toolbar filter: an external filter, so header filters keep working with it.
  const backOnlyRef = useRef(backOnly);
  useEffect(() => {
    backOnlyRef.current = backOnly;
    if (gridApi && !gridApi.isDestroyed()) gridApi.onFilterChanged();
  }, [gridApi, backOnly]);

  const handleGridReady = (params) => {
    setGridApi(params.api);
    onGridReadyApi?.(params.api);
  };

  const enabledFields = useMemo(() => {
    if (!Array.isArray(fields)) return [];
    return fields
      .filter((f) => f?.enabled)
      .slice()
      .sort((a, b) => Number(a?.order ?? 0) - Number(b?.order ?? 0));
  }, [fields]);

  const showFlags = activeFlagDefs(flagDefs).length > 0;

  const colDefs = useMemo(() => {
    const flagCol = {
      colId: "__newState",
      field: "newState",
      headerName: "New?",
      cellRenderer: NewStateCell,
      valueFormatter: (p) => newStateText(p.value),
      filterValueGetter: (p) => newStateText(p.data?.newState),
      comparator: makeTextComparator(newStateText),
      width: 100,
      flex: 0,
      pinned: "left",
      autoHeight: false,
      wrapText: false,
      cellStyle: (p) => {
        const top = topFlagDef(p.data, flagDefs);
        return top ? { borderLeft: "4px solid " + paletteEntry(top.color).marker } : null;
      },
    };
    const cols = [flagCol];
    if (showFlags) {
      cols.push({
        colId: "__flags",
        headerName: "Highlights",
        valueGetter: (p) => rowFlagDefs(p.data, flagDefs).map((d) => flagChip(d).name).join(", "),
        comparator: makeTextComparator(),
        cellRenderer: FlagsCell,
        width: 190,
        flex: 0,
        pinned: "left",
      });
    }
    cols.push(...enabledFields.map((f) => fieldColumn(f, lookups, canEditInternal)));
    return cols;
  }, [enabledFields, lookups, showFlags, flagDefs, canEditInternal]);

  const gridContext = useMemo(
    () => ({ lookups, api, onToast, canDownload, flagDefs, canEditInternal, readOnlyInternal, lastChange, onRetryInternal }),
    [lookups, api, onToast, canDownload, flagDefs, canEditInternal, readOnlyInternal, lastChange, onRetryInternal]
  );
  const editableShown = canEditInternal && enabledFields.some((f) => f.internal && !f.notLoaded);

  // Editability and the "Changed by" tooltips read the context: redraw NYA cells when it changes.
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    const columns = enabledFields.filter((f) => f.internal).map((f) => f.key);
    if (columns.length) gridApi.refreshCells({ columns, force: true });
  }, [gridApi, enabledFields, readOnlyInternal, lastChange]);

  // readOnlyEdit: the grid never writes into the row (the rows are also the cached copy); the
  // value goes to the hook, which keeps it as a pending edit until the server settles it.
  const handleEditRequest = (e) => {
    const column = e.colDef?.context?.internal;
    if (!column || !e.data) return;
    const value = fromEditor(column, e.newValue);
    if (sameInternalValue(e.oldValue ?? null, value)) return;
    onEditInternal?.(e.data, column, value);
  };

  // Names arrive in the background: redraw cells (incl. response authors) when they change, and
  // re-sort, since columns sort by the shown names.
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    gridApi.refreshCells({ force: true });
    gridApi.onSortChanged();
  }, [gridApi, lookups]);

  // Row click or Enter on a focused cell opens the RFI; Previous / Next follow the shown order.
  const openRow = (params) => onOpenRfi?.(params.data, displayedRows(params.api));
  // A click on an editable NYA cell is for editing (double-click), not for opening the RFI.
  const onEditableNyaCell = (params, target) => {
    const cell = target?.closest?.('[col-id^="nya:"]');
    if (!cell) return false;
    const colDef = params.api.getColumnDef?.(cell.getAttribute("col-id"));
    return !!colDef && (internalEditable({ ...params, colDef }) || cutEditable({ ...params, colDef }));
  };
  // A cut note: read its whole text first (the page opens the editor once it lands).
  const editCut = (params) => {
    if (!params.colDef?.context?.internal || !cutEditable(params)) return false;
    onEditCut?.(params.data, params.colDef.context.internal);
    return true;
  };
  const handleRowClicked = (params) => {
    if (!params.data || isControlClick(params.event) || isSelectingText()) return;
    if (onEditableNyaCell(params, params.event?.target)) return;
    openRow(params);
  };
  const handleCellKeyDown = (params) => {
    const e = params.event;
    if (params.data && e?.key === "F2" && !e.defaultPrevented && editCut(params)) {
      e.preventDefault();
      return;
    }
    if (!params.data || e?.key !== "Enter" || e.defaultPrevented || isControlClick(e)) return;
    // Enter starts or commits editing on an editable NYA cell, and while any editor is open
    if (params.api.getEditingCells?.().length > 0) return;
    if (params.colDef?.context?.internal && internalEditable(params)) return;
    if (editCut(params)) {
      e.preventDefault();
      return;
    }
    e.preventDefault();
    openRow(params);
  };

  const isBackFilterPresent = useMemo(() => () => backOnlyRef.current, []);
  const overlay = useMemo(
    () => `<span style="color:#64748b;font-size:14px">${escapeHtml(emptyMessage)}</span>`,
    [emptyMessage]
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-x-5 gap-y-1 border-b border-slate-100 px-4 pb-1.5 text-xs text-slate-600">
        {onOpenRfi ? (
          <span className="text-slate-500">{editableShown ? EDIT_HELP : "Click a row (or press Enter) to read the full RFI."}</span>
        ) : null}
        <span className="font-semibold text-slate-700">Row colour</span>
        {LEGEND.map((l) => (
          <span key={l.label} className="flex items-center gap-1.5">
            <span className={`h-3 w-3 shrink-0 rounded-full border ${l.swatch}`} aria-hidden="true" />
            {l.label}
          </span>
        ))}
      </div>

      <div className="min-h-0 w-full flex-1 overflow-hidden">
        <AgGridReact
          rowData={data || []}
          columnDefs={colDefs}
          getRowId={getRowId}
          defaultColDef={DEFAULT_COL_DEF}
          enableCellTextSelection={true}
          ensureDomOrder={true}
          pagination={true}
          paginationPageSize={20}
          theme={themeQuartz}
          rowSelection={ROW_SELECTION}
          getRowStyle={getRowStyle}
          onGridReady={handleGridReady}
          onRowClicked={onOpenRfi ? handleRowClicked : undefined}
          onCellKeyDown={onOpenRfi ? handleCellKeyDown : undefined}
          rowClass={onOpenRfi ? "cursor-pointer" : undefined}
          context={gridContext}
          overlayNoRowsTemplate={overlay}
          readOnlyEdit={true}
          onCellEditRequest={handleEditRequest}
          onCellDoubleClicked={editCut}
          isExternalFilterPresent={isBackFilterPresent}
          doesExternalFilterPass={passesBackFilter}
          stopEditingWhenCellsLoseFocus={true}
        />
      </div>
    </div>
  );
};

export default RFITable;
