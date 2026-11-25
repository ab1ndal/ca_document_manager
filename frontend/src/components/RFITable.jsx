import React, { useEffect, useMemo, useState } from 'react';
import { AllCommunityModule, ModuleRegistry, themeQuartz } from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { Undo2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge, NewStateBadge } from "@/components/Badges";
import { formatDate } from "@/lib/dates";
import { AccDisconnectedError, TimeoutError } from "@/lib/api";

ModuleRegistry.registerModules([AllCommunityModule]);

// Zip downloads stream a file from ACC/S3, so they get a longer (but still bounded) timeout.
const DOWNLOAD_TIMEOUT_MS = 120000;
const DECISION_COL = "__decision";

const formatValue = (value, field, userMap) => {
  if (value === undefined || value === null || value === '') {
    return '-';
  }

  const t = String(field?.type || 'string').toLowerCase();

  if (t === 'date' || t === 'datetime') return formatDate(value);
  if (t === 'userid') return userMap[value] || `ID: ${value}`;
  if (t === 'number' || t === 'int') return Number(value);
  if (t === 'boolean') return value ? 'Yes' : 'No';
  return String(value);
}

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
    <Button type="button" variant="outline" size="sm" onClick={handleDownload} disabled={loading}>
      {loading ? "Preparing..." : "Download"}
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
  if (row.decision === "accepted") {
    return (
      <div className="flex items-center gap-2">
        <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700">Accepted</Badge>
        <Button type="button" variant="ghost" size="sm" className="h-7 px-2" disabled={busy} onClick={() => onDecide?.(row, null)}>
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
      className="h-7 px-2 text-rose-700"
      disabled={busy}
      onClick={() => onDecide?.(row, "rejected")}
      title="Not part of this increment"
    >
      <X className="h-3.5 w-3.5" /> Reject
    </Button>
  );
};

const ResponsesCell = (props) => {
  const { value, context } = props;
  const userMap = context?.userMap ?? {};

  const [expanded, setExpanded] = useState(false);

  if (!Array.isArray(value) || value.length === 0) return <span>-</span>;

  const toTime = (v) => {
    const d = new Date(v);
    return Number.isNaN(d.getTime()) ? 0 : d.getTime();
  };

  const bestTime = (obj) => Math.max(toTime(obj?.updatedAt), toTime(obj?.createdAt));

  const sorted = [...value].sort((a, b) => bestTime(b) - bestTime(a));

  const maxShown = expanded ? sorted.length : 2;
  const shown = sorted.slice(0, maxShown);

  const formatLine = (item) => {
    const timeRaw = item.updatedAt || item.createdAt;
    const time = timeRaw ? formatDate(timeRaw) : '';
    const createdBy = item.createdBy || '';
    const name = userMap[createdBy] || createdBy;
    const status = item.status || '';
    const text = item.text || '';

    return `${time ? `[${time}] ` : ''}${status ? `(${status}) ` : ''}${name ? `${name}: ` : ''}\n${text}`.trim();
  };

  return (
    <div style={{ whiteSpace: "pre-wrap", lineHeight: "1.4" }}>
      {shown.map((item, idx) => (
        <div key={idx} style={{ marginBottom: 8 }}>
          {formatLine(item)}
        </div>
      ))}

      {sorted.length > 2 && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          style={{
            fontSize: 12,
            color: "#2563eb",
            textDecoration: "underline",
            background: "transparent",
            border: "none",
            padding: 0,
            cursor: "pointer"
          }}
        >
          {expanded ? "Show less" : `Show ${sorted.length - 2} more`}
        </button>
      )}
    </div>
  );
};

// Stable row identity: background reloads update rows in place (scroll/selection kept).
const getRowId = (p) => String(p.data.id);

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

  // Row colors
  const getRowStyle = (params) => {
    const status = (params.data.status || "").toLowerCase();
    if (!status) return null;
    if (status == "open"){
        return {background:'#ecfdf5'}
    }
    if (status === 'openrev1' || status === 'openrev2'){
        return {background: '#fffbeb'}
    }
    return null;
  }

  const colDefs = useMemo(() => {
    const fieldCols = enabledFields.map((field) => {
      const key = field.key;
      const t = String(field?.type || "string").toLowerCase();

      const col = {
        field: key,
        headerName: field.label ?? key,
        filter: true,
        sortable: true,
        resizable: true,
        wrapText: true,
        autoHeight: true,
        flex: 1,
        minWidth: 140,
        cellStyle: { textAlign: "left" }
      };

      if (key === "question") {
        col.flex = 3;
        col.minWidth = 500;
      }

      if (key === "title") {
        col.flex = 2;
        col.minWidth = 300;
      }

      if (t === "array[object]") {
        col.cellRenderer = ResponsesCell;
        col.valueGetter = (p) => p.data?.[key]; // ensures renderer gets the array
        col.flex = 3;
        col.minWidth = 500;
        return col;
      }

      if (key === "virtualFolderUrn") {
        col.cellRenderer = DownloadCell;
        col.valueGetter = (p) => p.data?.[key];
        col.minWidth = 160;
        col.flex = 0;
        return col;
      }

      col.valueFormatter = (p) => formatValue(p.value, field, userMap);
      return col;
    });

    const flagCol = {
      colId: "__newState",
      field: "newState",
      headerName: "New?",
      cellRenderer: NewStateCell,
      width: 100,
      minWidth: 100,
      maxWidth: 120,
      flex: 0,
      autoHeight: false,
      wrapText: false,
    };
    const matchedCol = {
      colId: "matchedBy",
      field: "matchedBy",
      headerName: "Matched by",
      minWidth: 140,
      flex: 1,
      valueFormatter: (p) => (p.value ? String(p.value) : "-"),
    };
    const cols = [flagCol, ...fieldCols, matchedCol];
    if (showDecision) {
      cols.push({
        colId: DECISION_COL,
        headerName: "Decision",
        valueGetter: (p) => p.data?.decision || "",
        cellRenderer: DecisionCell,
        minWidth: 180,
        flex: 0,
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

  const rowSelection = useMemo(() => {
    return { mode: 'singleRow' };
  }, []);

  // Default Column Definitions
  const defaultColDef = useMemo(() => ({
    sortable: true,
    resizable: true,
    filter: true,
    wrapText: true,
    autoHeight: true,
    headerClass: "justify-center", // <--- Centers the Header Text
    cellStyle: { wordBreak: 'normal', lineHeight: '1.6', paddingTop: '12px', paddingBottom: '12px', textAlign:'left', whiteSpace:'pre-wrap' }
  }), []);

  // Inline styles for the Legend Dots (Bypasses Tailwind issues)
  const legendDotStyle = {
    width: '12px',
    height: '12px',
    borderRadius: '50%',
    display: 'inline-block',
    marginRight: '8px',
    flexShrink: 0 // Prevents dot from squishing
  };
  // Container for each legend item (Dot + Text)
  const legendItemStyle = {
    display: 'flex',
    alignItems: 'center',
    marginRight: '24px' // Space between legend groups
  };

  return (
    <div className="flex flex-col h-full gap-3">

      {/* Legend */}
      <div className="flex flex-wrap items-center text-xs px-2 pt-2 border-b border-slate-100 pb-2 shrink-0">
        <span className="font-bold text-slate-700 uppercase tracking-wider" style={{ marginRight: '16px' }}>
          Legend:
        </span>

        <div style={legendItemStyle}>
          <span style={{...legendDotStyle, background: '#ecfdf5', border: '1px solid #6ee7b7'}}></span>
          <span className="text-slate-600">Open / New</span>
        </div>

        <div style={legendItemStyle}>
          <span style={{...legendDotStyle, background: '#fffbeb', border: '1px solid #fcd34d'}}></span>
          <span className="text-slate-600">Revision Requested</span>
        </div>
      </div>

      <div className="flex-1 min-h-0 w-full overflow-hidden">
        <AgGridReact
          rowData={data || []}
          columnDefs={colDefs}
          getRowId={getRowId}
          defaultColDef={defaultColDef}
          enableCellTextSelection={true}
          ensureDomOrder={true}
          pagination={true}
          paginationPageSize={20}
          theme={themeQuartz}
          rowSelection={rowSelection}
          getRowStyle={getRowStyle}
          onGridReady={handleGridReady}
          context={gridContext}
          overlayNoRowsTemplate={'<span style="color:#94a3b8;font-size:14px">No RFIs in this list</span>'}
        />
      </div>
    </div>
  );
};

export default RFITable;
