// AG Grid column definition of an NYA column (editors by type, sort and filter on the shown
// text). Editability reads the grid context, so column defs never depend on edits or cache state.
import { displayInternal, internalComparator, internalFilterText } from "@/lib/internalColumns";
import { HEADER_TIP_EDIT, HEADER_TIP_READ, isRetryable } from "@/lib/internalEditing";
import { columnHeader } from "@/lib/fieldCatalog";
import InternalCell, { NyaEditableHeader, NyaHeader } from "@/components/internal/InternalCell.jsx";

const isCut = (params) => {
  const key = params.colDef?.field;
  return Array.isArray(params.data?._internalTrunc) && params.data._internalTrunc.includes(key);
};
const mayEdit = (params) => {
  const ctx = params.context || {};
  return !!(ctx.canEditInternal && !ctx.readOnlyInternal && params.colDef?.context?.internal && params.data?.id);
};

/** Can this NYA cell be edited now? Reads the grid context, so column defs never depend on it. */
export const internalEditable = (params) => mayEdit(params) && !isCut(params);

/**
 * A cut Notes cell the user may edit: not editable as is (its value is a preview); double-click
 * or Enter first reads the whole text, then opens the editor.
 */
export const cutEditable = (params) => mayEdit(params) && isCut(params);

// Editor values: select editors use "" for blank; everything else goes to validateInternal as is.
export const fromEditor = (column, v) => {
  if (v === "" && (column.type === "choice" || column.type === "yesno" || column.type === "date")) return null;
  if (v === undefined) return null;
  return v;
};

/** Enter or F2 on a cell whose save failed (or is held) retries it instead of opening an editor. */
function retryKey(params) {
  const e = params.event;
  if (e?.type !== "keydown" || (e.key !== "Enter" && e.key !== "F2")) return false;
  const key = params.colDef?.field;
  if (!isRetryable(params.data?._editState?.[key])) return false;
  params.context?.onRetryInternal?.(params.data.id, params.colDef.context.internal);
  e.preventDefault?.();
  return true;
}

/** An NYA column: editors by type, sort and header filter on what the cell shows. */
export function internalColumn(field, canEditInternal) {
  const column = field.internal;
  const key = field.key;
  const t = column?.type;
  const col = {
    field: key,
    colId: key,
    context: { internal: column },
    headerName: columnHeader(field),
    headerTooltip: canEditInternal ? HEADER_TIP_EDIT : HEADER_TIP_READ,
    headerComponentParams: { innerHeaderComponent: canEditInternal ? NyaEditableHeader : NyaHeader },
    // the NYA zone: a tinted column (header and cells); a click selects, it never opens the RFI
    headerClass: "nya-header",
    flex: 1,
    minWidth: 140,
    editable: internalEditable,
    valueFormatter: (p) => displayInternal(column, p.value) ?? "—",
    filterValueGetter: (p) => internalFilterText(column, p.data?.[key]),
    comparator: internalComparator(column),
    cellRenderer: InternalCell,
    cellClass: (p) => (internalEditable(p) || cutEditable(p) ? "nya-cell nya-editable" : "nya-cell"),
    suppressKeyboardEvent: retryKey,
  };
  if (t === "text") return { ...col, cellEditor: "agTextCellEditor", cellEditorParams: { maxLength: 500 }, cellRendererParams: { clamp: 2 } };
  if (t === "notes") {
    return {
      ...col,
      cellEditor: "agLargeTextCellEditor",
      cellEditorPopup: true,
      cellEditorParams: { maxLength: 10000, rows: 10, cols: 60 },
      cellRendererParams: { clamp: 3 },
      flex: 2,
      minWidth: 260,
    };
  }
  if (t === "date") return { ...col, cellEditor: "agDateStringCellEditor", flex: 0, width: 150 };
  if (t === "number") return { ...col, cellEditor: "agNumberCellEditor", flex: 0, width: 140 };
  if (t === "yesno") {
    return {
      ...col,
      cellEditor: "agSelectCellEditor",
      cellEditorParams: { values: ["", true, false], formatValue: (v) => (v === "" || v == null ? "—" : v ? "Yes" : "No") },
      flex: 0,
      width: 130,
    };
  }
  if (t === "choice") {
    return {
      ...col,
      cellEditor: "agSelectCellEditor",
      cellEditorParams: (p) => {
        const options = column.options || [];
        const current = p.value;
        // a retired option is offered only while it is the cell's current value
        const ids = options.filter((o) => !o.retired || o.id === current).map((o) => o.id);
        return { values: ["", ...ids], formatValue: (v) => (v === "" || v == null ? "— None —" : displayInternal(column, v)) };
      },
    };
  }
  return col;
}

