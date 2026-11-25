import React, { useEffect, useMemo, useState } from 'react';
import { AllCommunityModule, ModuleRegistry, themeQuartz } from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { Undo2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge, NewStateBadge } from "@/components/Badges";
import { formatCalendarDate, formatDate, formatDateTime } from "@/lib/dates";
import { matchedByLabel, statusLabel, userName } from "@/lib/labels";
import { AccDisconnectedError, TimeoutError } from "@/lib/api";

ModuleRegistry.registerModules([AllCommunityModule]);

// Zip downloads stream a file from ACC/S3, so they get a longer (but still bounded) timeout.
const DOWNLOAD_TIMEOUT_MS = 120000;
const DECISION_COL = "__decision";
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

/** Display text for a cell; also used for column filters so they match what is shown. */
const formatValue = (value, field, userMap) => {
  if (isEmpty(value)) return '-';
  const t = fieldType(field);
  if (t === "date") return formatCalendarDate(value);
  if (isDateType(t)) return formatDate(value);
  if (t === 'userid') return userName(value, userMap);
  if (t === 'number' || t === 'int') return String(Number(value));
  if (t === 'boolean') return value ? 'Yes' : 'No';
  if (STATUS_KEYS.has(field?.key)) return statusLabel(value);
  return String(value);
};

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

const DownloadCell = (props) => {
  const storageUrn = props.value; // this is virtualFolderUrn
  const customIdentifier = props.data?.customIdentifier || "RFI";
  const { api, onToast } = props.context || {};
  const [loading, setLoading] = useState(false);

  if (!storageUrn) return <span>-</span>;

  const handleDownload = async () => {
    try {
      setLoading(true);
      const blob = await api.blob("/api/acc/download-zip", {
        body: { storageUrn, customIdentifier },
        timeoutMs: DOWNLOAD_TIMEOUT_MS,
      });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${customIdentifier}.zip`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch (e) {
      let msg = `Couldn't download ${customIdentifier}.`;
      if (e instanceof TimeoutError) msg = `Download of ${customIdentifier} timed out — please try again.`;
      else if (e instanceof AccDisconnectedError) msg = "ACC is disconnected — downloads need an admin to reconnect.";
      onToast?.(msg, "error");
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
      aria-label={`Download attachments for RFI ${customIdentifier}`}
    >
      {loading ? "Preparing…" : "Download"}
    </Button>
  );
};

const NewStateCell = (props) => <NewStateBadge state={props.data?.newState} />;

// Included list: an "Accepted" badge with Undo, or Reject for automatic matches.
const DecisionCell = (props) => {
  const row = props.data;
  const { onDecide, canDecide, pending } = props.context || {};
  if (!row) return null;
  const busy = !canDecide || !!pending?.[row.id];
  const rfi = row.customIdentifier || "this RFI";
  if (row.decision === "accepted") {
    return (
      <div className="flex items-center gap-2">
        <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">Accepted</Badge>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2"
          disabled={busy}
          onClick={() => onDecide?.(row, null)}
          aria-label={`Undo accept for RFI ${rfi}`}
        >
          <Undo2 className="h-3.5 w-3.5" /> Undo
        </Button>
      </div>
    );
  }
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      className="h-7 px-2 text-rose-700 hover:bg-rose-50 hover:text-rose-800"
      disabled={busy}
      onClick={() => onDecide?.(row, "rejected")}
      title="Not part of this increment"
      aria-label={`Reject RFI ${rfi} from this increment`}
    >
      <X className="h-3.5 w-3.5" /> Reject
    </Button>
  );
};

const toTime = (v) => {
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? 0 : d.getTime();
};
const bestTime = (obj) => Math.max(toTime(obj?.updatedAt), toTime(obj?.createdAt));

const ResponsesCell = (props) => {
  const { value, context } = props;
  const userMap = context?.userMap ?? {};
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
        const name = userName(item.createdBy, userMap);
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

/** Column sizing and rendering by field key/type: narrow fixed columns for short values. */
function fieldColumn(field, userMap) {
  const key = field.key;
  const t = fieldType(field);
  const display = (v) => formatValue(v, field, userMap);

  const col = {
    field: key,
    headerName: field.label ?? key,
    flex: 1,
    minWidth: 140,
    valueFormatter: (p) => display(p.value),
    filterValueGetter: (p) => display(p.data?.[key]),
    cellRenderer: TextCell,
  };

  if (t === "array[object]") {
    return { ...col, valueFormatter: undefined, filterValueGetter: undefined, cellRenderer: ResponsesCell, flex: 3, minWidth: 380 };
  }
  if (key === "virtualFolderUrn") {
    return { ...col, valueFormatter: undefined, filterValueGetter: undefined, cellRenderer: DownloadCell, filter: false, flex: 0, width: 150 };
  }
  if (key === "customIdentifier") return { ...col, flex: 0, width: 110, pinned: "left" };
  if (key === "title") return { ...col, flex: 2, minWidth: 260, cellRendererParams: { clamp: 2 } };
  if (key === "question") return { ...col, flex: 3, minWidth: 380, cellRendererParams: { clamp: 4 } };
  if (isDateType(t)) {
    // Dates show MM/DD/YYYY (PT); hover gives the full PT date-time for timestamps.
    return { ...col, flex: 0, width: 140, cellRendererParams: { tooltip: (v) => (isEmpty(v) || t === "date" ? "" : formatDateTime(v)) } };
  }
  if (STATUS_KEYS.has(key)) return { ...col, flex: 0, width: 150 };
  if (t === "number" || t === "int" || t === "boolean") return { ...col, flex: 0, width: 130 };
  if (t === "userid") return { ...col, minWidth: 170 };
  return col;
}

const LEGEND = [
  { label: "Open", swatch: "border-emerald-300 bg-emerald-50" },
  { label: "Revision requested (Open Rev. 1/2)", swatch: "border-amber-300 bg-amber-50" },
];

const RFITable = ({
  data,
  fields,
  userMap,
  onGridReadyApi,
  api,
  onToast,
  onDecide,
  canDecide = true,
  showDecision = false,
  pending,
  emptyMessage = "No RFIs in this list",
}) => {
  const [gridApi, setGridApi] = useState(null);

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

  const colDefs = useMemo(() => {
    const flagCol = {
      colId: "__newState",
      field: "newState",
      headerName: "New?",
      cellRenderer: NewStateCell,
      valueFormatter: (p) => (p.value === "new" ? "New" : p.value === "updated" ? "Updated" : ""),
      filterValueGetter: (p) => (p.data?.newState === "new" ? "New" : p.data?.newState === "updated" ? "Updated" : ""),
      width: 100,
      flex: 0,
      pinned: "left",
      autoHeight: false,
      wrapText: false,
    };
    const cols = [flagCol, ...enabledFields.map((f) => fieldColumn(f, userMap))];
    if (showDecision) {
      // "Matched by" only means something in increment views (Custom Search is all "Search text").
      cols.push({
        colId: "matchedBy",
        field: "matchedBy",
        headerName: "Matched by",
        minWidth: 150,
        flex: 1,
        valueFormatter: (p) => matchedByLabel(p.value) || "-",
        filterValueGetter: (p) => matchedByLabel(p.data?.matchedBy),
      });
      cols.push({
        colId: DECISION_COL,
        headerName: "Decision",
        valueGetter: (p) => p.data?.decision || "",
        cellRenderer: DecisionCell,
        width: 170,
        flex: 0,
        pinned: "right",
        filter: false,
        autoHeight: false,
        wrapText: false,
      });
    }
    return cols;
  }, [enabledFields, userMap, showDecision]);

  const gridContext = useMemo(
    () => ({ userMap, api, onToast, onDecide, canDecide, pending }),
    [userMap, api, onToast, onDecide, canDecide, pending]
  );

  // Cell renderers read flags from the context; redraw the decision cells when they change.
  useEffect(() => {
    if (gridApi && showDecision && !gridApi.isDestroyed()) {
      gridApi.refreshCells({ columns: [DECISION_COL], force: true });
    }
  }, [gridApi, showDecision, canDecide, pending]);

  const overlay = useMemo(
    () => `<span style="color:#64748b;font-size:14px">${escapeHtml(emptyMessage)}</span>`,
    [emptyMessage]
  );

  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 flex-wrap items-center gap-x-5 gap-y-1 border-b border-slate-100 px-4 pb-2 text-xs text-slate-600">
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
          context={gridContext}
          overlayNoRowsTemplate={overlay}
        />
      </div>
    </div>
  );
};

export default RFITable;
