// AG Grid column definition of an NYA column (editors by type, sort and filter on the shown
// text). Editability reads the grid context, so column defs never depend on edits or cache state.
import { displayInternal, internalComparator, internalFilterText } from "@/lib/internalColumns";
import { HEADER_TIP_EDIT, HEADER_TIP_READ, flashPhase, isRetryable } from "@/lib/internalEditing";
import { lockOnCell } from "@/lib/cellLocks";
import { columnHeader } from "@/lib/fieldCatalog";
import InternalCell, { NyaEditableHeader, NyaHeader } from "@/components/internal/InternalCell.jsx";
import { PersonCellEditor } from "@/components/internal/PersonPicker.jsx";
import { FilesCellEditor } from "@/components/internal/FilesPicker.jsx";
import { PERSON_KEYS } from "@/lib/personPicker";
import { DEFAULT_COL_DEF, MIN_COL_WIDTH } from "@/lib/gridDefaults";

const isCut = (params) => {
  const key = params.colDef?.field;
  return Array.isArray(params.data?._internalTrunc) && params.data._internalTrunc.includes(key);
};
/** The lock someone else holds on this grid cell (a person, my other tab, a save on its way), or null. */
export const cellLockOf = (params) =>
  params?.data?.id != null && params.colDef?.field ? lockOnCell(params.context, params.data.id, params.colDef.field) : null;
const mayEdit = (params) => {
  const ctx = params.context || {};
  return !!(ctx.canEditInternal && !ctx.readOnlyInternal && params.colDef?.context?.internal && params.data?.id) && !cellLockOf(params);
};

/** Can this NYA cell be edited now? Reads the grid context, so column defs never depend on it. */
export const internalEditable = (params) => mayEdit(params) && !isCut(params);

/**
 * A cut Notes cell the user may edit: not editable as is (its value is a preview); a click,
 * Enter or F2 first reads the whole text, then opens the editor.
 */
export const cutEditable = (params) => mayEdit(params) && isCut(params);

// Editor values: select editors use "" for blank; the person picker gives {team, allowInactive};
// everything else goes to validateInternal as is.
export const fromEditor = (column, v) => {
  if (column.type === "person" && v && typeof v === "object" && !Array.isArray(v)) return v.team ?? null;
  if (v === "" && (column.type === "choice" || column.type === "yesno" || column.type === "date")) return null;
  if (v === undefined) return null;
  return v;
};

/** Enter or F2 on a cell whose save failed (or is held) retries it instead of opening an editor. */
export function retryKey(params) {
  const e = params.event;
  if (e?.type !== "keydown" || (e.key !== "Enter" && e.key !== "F2")) return false;
  const key = params.colDef?.field;
  if (!isRetryable(params.data?._editState?.[key])) return false;
  params.context?.onRetryInternal?.(params.data.id, params.colDef.context.internal);
  e.preventDefault?.();
  return true;
}

/**
 * Enter or F2 on a cell someone else is editing: take over (asks first; `edit_settings`) or, for
 * my other tab, continue here at once. Never while an editor is open.
 */
function lockKey(params) {
  const e = params.event;
  if (params.editing || e?.type !== "keydown" || (e.key !== "Enter" && e.key !== "F2")) return false;
  const ctx = params.context || {};
  if (!ctx.canEditInternal) return false;
  const lock = cellLockOf(params);
  if (!lock || lock.saving) return false;
  const column = params.colDef.context.internal;
  if (lock.otherTab) ctx.onEditHere?.(params.data, column);
  else if (ctx.canTakeOver) ctx.onAskTakeOver?.(params.data, column, lock);
  else return false; // the cell's key handler says who is editing
  e.preventDefault?.();
  return true;
}

/**
 * Tab or Enter in an open editor whose first input's reservation is still on its way: held until
 * the answer (the grid context's `lockBarrier`), so the save never goes without it.
 */
const barrierKey = (params) => !!params.context?.lockBarrier?.(params);

/**
 * Tab / Shift+Tab in an open editor: save it, then move focus to the next / previous cell of
 * any column without opening that cell (the grid's own Tab opens the next editable one).
 */
export function tabKey(params) {
  const e = params.event;
  if (!params.editing || e?.type !== "keydown" || e.key !== "Tab") return false;
  e.preventDefault?.();
  const grid = params.api;
  grid.stopEditing(false);
  if (e.shiftKey) grid.tabToPreviousCell();
  else grid.tabToNextCell();
  return true;
}

/** The updated mark of a teammate's value (`context.flash`), from its arrival time. */
function flashClass(params) {
  const at = params.context?.flash?.[`${params.data?.id}|${params.colDef?.field}`];
  const phase = flashPhase(at);
  return phase === "on" ? " nya-flash" : phase === "fade" ? " nya-flash-fade" : "";
}

/**
 * An NYA column: editors by type, sort and header filter on what the cell shows. Person labels
 * come from the grid context's `internalPeople` (the view's map), and the comparator reads them
 * through `getPeople()` at sort time, so the definition never depends on them.
 */
export function internalColumn(field, canEditInternal, getPeople = undefined) {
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
    // the NYA zone: a tinted column (header and cells); one click edits an editable cell
    headerClass: "nya-header",
    flex: 1,
    minWidth: MIN_COL_WIDTH.text,
    editable: internalEditable,
    valueFormatter: (p) => displayInternal(column, p.value, p.context?.internalPeople) ?? "—",
    filterValueGetter: (p) => internalFilterText(column, p.data?.[key], p.context?.internalPeople),
    comparator: internalComparator(column, getPeople),
    cellRenderer: InternalCell,
    cellClass: (p) => (internalEditable(p) || cutEditable(p) ? "nya-cell nya-editable" : "nya-cell") + flashClass(p),
    suppressKeyboardEvent: (p) => retryKey(p) || lockKey(p) || barrierKey(p) || tabKey(p),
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
      minWidth: MIN_COL_WIDTH.wide,
    };
  }
  if (t === "date") return { ...col, cellEditor: "agDateStringCellEditor", flex: 0, width: 150, minWidth: DEFAULT_COL_DEF.minWidth };
  // a team is edited with the person picker (a popup in the grid's own popup layer, no portal);
  // while it is open the grid leaves its keys to it (Enter toggles, Tab moves inside the picker, Escape cancels)
  if (t === "person") {
    return {
      ...col,
      cellEditor: PersonCellEditor,
      cellEditorPopup: true,
      cellEditorPopupPosition: "under",
      suppressKeyboardEvent: (p) => retryKey(p) || lockKey(p) || (!!p.editing && PERSON_KEYS.has(p.event?.key)),
      minWidth: MIN_COL_WIDTH.person,
    };
  }
  // a Files cell: names as download links; the editor is a checklist of the RFI's ACC files
  if (t === "files") {
    return { ...col, cellEditor: FilesCellEditor, cellEditorPopup: true, cellEditorPopupPosition: "under", minWidth: MIN_COL_WIDTH.wide };
  }
  if (t === "number") return { ...col, cellEditor: "agNumberCellEditor", flex: 0, width: 140, minWidth: DEFAULT_COL_DEF.minWidth };
  if (t === "yesno") {
    return {
      ...col,
      cellEditor: "agSelectCellEditor",
      cellEditorParams: { values: ["", true, false], formatValue: (v) => (v === "" || v == null ? "—" : v ? "Yes" : "No") },
      flex: 0,
      width: 130,
      minWidth: DEFAULT_COL_DEF.minWidth,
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

