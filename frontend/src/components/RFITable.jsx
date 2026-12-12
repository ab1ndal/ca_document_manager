import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { AllCommunityModule, ModuleRegistry, themeQuartz } from 'ag-grid-community';
import { AgGridReact } from 'ag-grid-react';
import { DEFAULT_COL_DEF, HEADER_MARK_PX, MIN_COL_WIDTH, headerFontOf, headerTextMeasure, withHeaderRoom } from '@/lib/gridDefaults';
import { Button } from "@/components/ui/button";
import { Badge, NewStateBadge, NyaBadge } from "@/components/Badges";
import { formatDate, formatDateTime } from "@/lib/dates";
import { statusLabel, userName } from "@/lib/labels";
import { formatCell } from "@/lib/cellFormat";
import { makeFieldComparator, makeTextComparator } from "@/lib/sortCompare";
import { NAME_MISSING, NAME_MISSING_HINT, columnHeader } from "@/lib/fieldCatalog";
import { activeFlagDefs, flagChip, rowFlagDefs, topFlagDef } from "@/lib/flags";
import { paletteEntry } from "@/lib/highlightPalette";
import { downloadErrorText, fetchItemZip, isBusyError, saveBlob } from "@/lib/attachments";
import { isDownloadUnavailable } from "@/lib/submittalDetail";
import { daysLateWords } from "@/lib/personTally";
import { sameInternalValue } from "@/lib/internalColumns";
import { BACK_PILL, FLASH_FADE_MS, FLASH_MS, backTip, editHelp, readHelp } from "@/lib/internalEditing";
import { EDIT_HERE, OTHER_TAB_TOAST, cellKey, focusedChangeLine, lockedToast } from "@/lib/cellLocks";
import { cellLockOf, cutEditable, fromEditor, internalColumn, internalEditable } from "@/components/internal/internalColumnDef";
import TakeOverDialog from "@/components/internal/TakeOverDialog.jsx";
import IdleCountdown from "@/components/internal/IdleCountdown.jsx";
import PresenceBar from "@/components/PresenceBar.jsx";
import TableInfo from "@/components/TableInfo.jsx";
import { barPeople, presenceCss, presenceTip } from "@/lib/presence";
import { useItemKind } from "@/hooks/useItemKind";
import { DEFAULT_KIND, isEarlierRound, isSuperseded, kindUi, legendFor, numberLabel, roundHint, roundOf, roundSuffix, rowTint } from "@/lib/itemKinds";

ModuleRegistry.registerModules([AllCommunityModule]);
const STATUS_KEYS = new Set(["status", "previousStatus"]);

// Row tints and their legend come from the page's kind (lib/itemKinds.js `statusTint` /
// `legend`: RFIs by status, submittals by state; the legend uses the same colours).

const fieldType = (field) => String(field?.type || "string").toLowerCase();
const isDateType = (t) => t === "date" || t === "datetime";
const isEmpty = (v) => v === undefined || v === null || v === "";

const CLAMP = { 2: "line-clamp-2", 4: "line-clamp-4" };

/**
 * Plain value cell. `clamp` limits long text to N lines (full text on hover); `tooltip`
 * returns hover text for the raw value (e.g. the full PT date-time behind a date). A value the
 * row leaves blank on purpose (`_blank[key]`: an earlier revision's open-round field) shows a
 * muted "—" that says why on hover, never an unexplained gap.
 */
/** Why a cell is blank on purpose (`_blank[key]`), when its value is empty; else null. */
const blankWhy = (value, data, colDef) =>
  (isEmpty(value) || (Array.isArray(value) && !value.length) ? data?._blank?.[colDef?.field] : null) || null;

/** The muted "—" of a cell left blank on purpose, saying why on hover and to screen readers. */
const BlankMark = ({ why }) => (
  <div className="text-slate-600" title={`Blank: ${why}`}>
    —<span className="sr-only"> (blank: {why})</span>
  </div>
);

const TextCell = ({ value, valueFormatted, clamp, tooltip, data, colDef }) => {
  const why = blankWhy(value, data, colDef);
  if (why) return <BlankMark why={why} />;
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
 * The item's number (the kind's `numberKey`; "No number", muted, for an unnumbered submittal),
 * plus a "Back with NYA" pill (in words, never colour alone) when an RFI is a new round of one
 * NYA answered before (`_backWithNya` = the date it came back; never set on submittals).
 * A submittal revision row adds a quiet " rev N" (same face, muted, tabular numerals) and, on
 * an earlier revision, a muted second line naming the current one; a review round row of a
 * reopened RFI adds " (reopened)" and a muted "Round 2 of 2" / "Earlier round · 1 of 2" line.
 */
const TAG = "inline-flex min-w-0 max-w-full items-center gap-1 rounded-full border px-1.5 py-px text-[11px] font-semibold leading-4 whitespace-nowrap";
const STATE_TAG = {
  new: { text: "New", className: "border-sky-200 bg-sky-50 text-sky-800" },
  updated: { text: "Updated", className: "border-violet-200 bg-violet-50 text-violet-800" },
};

/**
 * One compact line of tags under the item number (#22: no pinned "New?" / "Highlights"
 * columns widening the frozen pane): New / Updated since the last "Mark all seen", the top
 * highlight (its name cut to fit, "+N" for more, every name on hover and for screen readers)
 * and "Back with NYA". `row` is null when the number cell does not carry the state and the
 * highlights (the separate columns then show them); `back` is shown either way.
 */
export function RowMarks({ row, flagDefs, back }) {
  const state = STATE_TAG[row?.newState] || null;
  const flags = row ? rowFlagDefs(row, flagDefs).map(flagChip) : [];
  if (!state && !flags.length && !back) return null;
  const [top, ...rest] = flags;
  const highlights = flags.length ? `Highlight${flags.length > 1 ? "s" : ""}: ${flags.map((f) => f.name).join(", ")}` : "";
  return (
    <div className="mt-1 flex min-w-0 flex-wrap items-center gap-1">
      {state ? (
        <span className={`${TAG} ${state.className}`} title={`${state.text} since you last marked all seen`}>
          {state.text}
        </span>
      ) : null}
      {top ? (
        <span
          className={TAG}
          style={{ background: top.color.chip.bg, color: top.color.chip.text, borderColor: top.color.chip.border }}
          title={highlights}
        >
          <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ background: top.color.marker }} />
          <span aria-hidden="true" className="min-w-0 truncate">{top.name}</span>
          {rest.length ? <span aria-hidden="true" className="shrink-0 tabular-nums">+{rest.length}</span> : null}
          <span className="sr-only">{highlights}</span>
        </span>
      ) : null}
      {back ? (
        <span className={`${TAG} border-violet-300 bg-violet-50 text-violet-900`} title={backTip(formatDate(back))}>
          {BACK_PILL}
        </span>
      ) : null}
    </div>
  );
}

// the overdue filter's tag, from the row's own `_daysLate` (a column sort keeps it right)
function DaysLateTag({ row }) {
  const d = row?._daysLate;
  if (!Number.isInteger(d)) return null;
  return <div className="text-xs leading-4 text-red-700 tabular-nums">{daysLateWords(d)}</div>;
}

export const RfiNumberCell = (props) => {
  const ui = useItemKind();
  const back = props.data?._backWithNya;
  const unnumbered = ui.kind !== DEFAULT_KIND && isEmpty(props.value);
  const rev = ui.kind !== DEFAULT_KIND ? props.data?.revision : null;
  const marks = props.marks ? props.data : null;
  if (Number.isInteger(rev)) {
    const current = props.data?.currentRevision;
    return (
      <div title={numberLabel(props.data, ui)}>
        <div>
          {unnumbered ? <span className="text-slate-500">{ui.noNumber}</span> : <span>{props.valueFormatted ?? String(props.value)}</span>}
          <span className="whitespace-nowrap text-slate-600 tabular-nums"> rev {rev}</span>
        </div>
        {isSuperseded(props.data) ? (
          <div className="text-xs leading-4 text-slate-600">
            {Number.isInteger(current) ? `Superseded by rev ${current}` : "Superseded"}
          </div>
        ) : null}
        <DaysLateTag row={props.data} />
        <RowMarks row={marks} flagDefs={props.flagDefs} />
      </div>
    );
  }
  // a review round row of a reopened RFI: " (reopened)" quiet after the number, and a muted
  // second line placing the round ("Round 2 of 2", "Earlier round · 1 of 2")
  if (ui.kind === DEFAULT_KIND && roundOf(props.data) !== null) {
    const suffix = roundSuffix(props.data);
    return (
      <div title={numberLabel(props.data, ui)}>
        <div>
          {isEmpty(props.value) ? <span className="text-slate-500">{ui.noNumber}</span> : <span>{props.valueFormatted ?? String(props.value)}</span>}
          {suffix ? <span className="whitespace-nowrap text-slate-600">{suffix}</span> : null}
        </div>
        <div className="text-xs leading-4 text-slate-600 tabular-nums">{roundHint(props.data)}</div>
        <DaysLateTag row={props.data} />
        <RowMarks row={marks} flagDefs={props.flagDefs} back={back} />
      </div>
    );
  }
  return (
    <div>
      {unnumbered ? <div className="text-slate-500">{ui.noNumber}</div> : <TextCell {...props} />}
      <DaysLateTag row={props.data} />
      <RowMarks row={marks} flagDefs={props.flagDefs} back={back} />
    </div>
  );
};

/**
 * Every file of the item as one zip (the server resolves the files from the item id). The
 * column is the kind's `downloadKey` (RFIs: the folder; submittals: the file count), so the
 * value only tells whether there is anything to download. A refused download (409) also shows
 * its words in the cell, next to the toast.
 */
export const DownloadCell = (props) => {
  const ui = useItemKind();
  const hasFiles = ui.kind === DEFAULT_KIND ? !!props.value : Number(props.value) > 0;
  // files are per RFI: a review round's row downloads its RFI's files
  const itemId = props.data?.rfiId || props.data?.id;
  const number = numberLabel(props.data, ui);
  const shownNumber = number || ui.noun;
  const { api, onToast, canDownload } = props.context || {};
  const [loading, setLoading] = useState(false);
  const [refused, setRefused] = useState("");

  if (!hasFiles || !itemId || !canDownload) return <span>-</span>;

  const handleDownload = async () => {
    try {
      setLoading(true);
      setRefused("");
      saveBlob(await fetchItemZip(api, { kind: ui.kind, id: itemId }), `${shownNumber}.zip`);
    } catch (e) {
      const text = downloadErrorText(e, number, ui.kind);
      if (isDownloadUnavailable(e)) setRefused(text);
      // busy is temporary: a warning that says when to retry, not an error
      onToast?.(text, isBusyError(e) ? "warning" : "error");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-1">
      <Button
        type="button"
        variant="outline"
        size="sm"
        onClick={handleDownload}
        disabled={loading}
        aria-label={`Download all attachments of ${ui.noun} ${shownNumber} as a zip`}
      >
        {loading ? "Preparing…" : "Download all"}
      </Button>
      {refused ? <p role="status" className="text-xs leading-snug text-amber-800">{refused}</p> : null}
    </div>
  );
};

/**
 * A submittal party list (`partylist`: `[{name, isNya, response?, open?}]`, names only): one
 * line per party, NYA's marked, a reviewer's response word after its name.
 */
export const PartyListCell = ({ value, data, colDef }) => {
  const parties = Array.isArray(value) ? value.filter((p) => p && typeof p === "object" && p.name) : [];
  const why = parties.length ? null : blankWhy(value, data, colDef);
  if (why) return <BlankMark why={why} />;
  if (!parties.length) return <span>-</span>;
  return (
    <ul className="space-y-0.5">
      {parties.map((p, i) => (
        <li key={`${p.name}-${i}`} className="flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
          <span className={p.isNya ? "font-semibold text-slate-900" : undefined}>{p.name}</span>
          {p.isNya ? <NyaBadge /> : null}
          {p.response ? <span className="text-xs text-slate-500">{p.response}</span> : null}
        </li>
      ))}
    </ul>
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

  if (!Array.isArray(value) || value.length === 0) {
    const why = blankWhy(value, props.data, props.colDef);
    return why ? <BlankMark why={why} /> : <span>-</span>;
  }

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
// An earlier submittal revision or an earlier review round of a reopened RFI: its record cells
// are muted (index.css `row-superseded`); NYA cells keep full contrast, so they never look
// read-only.
const getRowClass = (p) => (isSuperseded(p.data) || isEarlierRound(p.data) ? "row-superseded" : undefined);

const newStateText = (v) => (v === "new" ? "New" : v === "updated" ? "Updated" : "");

// A click meant for a control inside the cell (Download, "Show all", Retry) or one that ended a
// text selection (cells allow copying text) never starts an editor; a double-click on a
// control never opens the item.
const isControlClick = (event) => !!event?.target?.closest?.("button, a, input, select, textarea, [role='button']");
const isSelectingText = () => !!window.getSelection?.()?.toString();
/** How an editor was started stays known this long (the grid says "started" a turn later). */
const START_REASON_MS = 1000;
// Keys that start an editor with what they type: that editor reserves its cell at once.
const isTypingKey = (e) =>
  e.key === "Backspace" || e.key === "Delete" ||
  (typeof e.key === "string" && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey);

/** The grid's rows in display order (after its sort and column filters). */
function displayedRows(gridApi) {
  const rows = [];
  gridApi?.forEachNodeAfterFilterAndSort((n) => n.data && rows.push(n.data));
  return rows;
}


/** Keys of two cell maps ("<itemId>|nya:<id>" -> anything) whose entries differ. */
function changedKeys(prev, next) {
  const out = [];
  for (const k of Object.keys(next || {})) if (prev?.[k] !== next[k]) out.push(k);
  for (const k of Object.keys(prev || {})) if (!(k in (next || {}))) out.push(k);
  return out;
}

/** Redraw only these cells ("<itemId>|nya:<id>"), never the whole grid. */
function refreshCellKeys(gridApi, keys) {
  if (!gridApi || gridApi.isDestroyed?.() || !keys.length) return;
  for (const k of keys) {
    const i = k.indexOf("|nya:");
    if (i < 0) continue;
    const node = gridApi.getRowNode(k.slice(0, i));
    const colId = k.slice(i + 1);
    if (node && gridApi.getColumn(colId)) gridApi.refreshCells({ rowNodes: [node], columns: [colId], force: true });
  }
}

// Keys refused on a cell someone else edits: Enter, F2, Backspace, Delete and printable keys.
const isEditKey = (e) =>
  e.key === "Enter" || e.key === "F2" || e.key === "Backspace" || e.key === "Delete" ||
  (typeof e.key === "string" && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey);
/** A refused key says who is editing at most this often per cell. */
const LOCKED_TOAST_EVERY_MS = 5000;
/** A cell just taken over stays editable here until the stream's own lock event arrives. */
const CLAIM_MS = 5000;

/** The open editor's element (inline or Notes' popup). */
const editorElement = (root) =>
  root?.querySelector?.(".ag-popup-editor, .ag-cell-inline-editing") ?? document.querySelector(".ag-popup-editor");


const escapeHtml = (s) =>
  String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// Single-row selection keeps the row highlighted while reading across wide rows; no checkbox
// column (selection drives no action).
const EMPTY_PEOPLE = Object.freeze({});
/** {get, set}: the latest value, read later (an AG Grid comparator runs at sort time). */
function latestReader() {
  let value = EMPTY_PEOPLE;
  return { get: () => value, set: (v) => { value = v; } };
}
const ROW_SELECTION = { mode: 'singleRow', checkboxes: false, enableClickSelection: true };


/** Header text of an unnamed field's column, with its "Name missing" mark (sort/filter stay AG Grid's). */
export function UnnamedHeader({ displayName }) {
  return (
    <span className="flex min-w-0 max-w-full items-center gap-1.5">
      <span className="grid-header-text min-w-0">{displayName}</span>
      <Badge className="shrink-0 border-amber-200 bg-amber-50 text-amber-800">{NAME_MISSING}</Badge>
    </span>
  );
}

/**
 * Column sizing and rendering by field key/type: narrow fixed columns for short values; every
 * column at least as wide as its header's longest word (`measure`, the header font), so a
 * header wraps between words and never splits one.
 */
// exported for its tests (column sizes, header wrapping)
// eslint-disable-next-line react-refresh/only-export-components
export function fieldColumn(field, lookups, canEditInternal, kind = DEFAULT_KIND, getPeople = undefined, measure = headerTextMeasure()) {
  const nya = field.internal && !field.notLoaded;
  const marks = nya ? HEADER_MARK_PX.nya : field.unnamed ? HEADER_MARK_PX.unnamed : 0;
  return withHeaderRoom(baseColumn(field, lookups, canEditInternal, kind, getPeople), measure, marks);
}

function baseColumn(field, lookups, canEditInternal, kind, getPeople) {
  const ui = kindUi(kind);
  if (field.internal && !field.notLoaded) return internalColumn(field, canEditInternal, getPeople);
  const key = field.key;
  const t = fieldType(field);
  const display = (v) => formatCell(v, field, lookups);

  const col = {
    field: key,
    headerName: columnHeader(field),
    flex: 1,
    minWidth: MIN_COL_WIDTH.text,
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
    return { ...col, valueFormatter: undefined, filterValueGetter: undefined, cellRenderer: ResponsesCell, flex: 3, minWidth: MIN_COL_WIDTH.widest };
  }
  if (t === "partylist") {
    // the filter and sort read the shown names (formatCell / sortKey), never ids
    return { ...col, valueFormatter: undefined, cellRenderer: PartyListCell, minWidth: MIN_COL_WIDTH.person };
  }
  if (key === ui.downloadKey) {
    return { ...col, valueFormatter: undefined, filterValueGetter: undefined, cellRenderer: DownloadCell, filter: false, flex: 0, width: 150, minWidth: DEFAULT_COL_DEF.minWidth };
  }
  if (key === ui.numberKey) return { ...col, flex: 0, width: 130, minWidth: DEFAULT_COL_DEF.minWidth, pinned: "left", cellRenderer: RfiNumberCell };
  if (key === "title") return { ...col, flex: 2, minWidth: MIN_COL_WIDTH.wide, cellRendererParams: { clamp: 2 } };
  if (key === "question") return { ...col, flex: 3, minWidth: MIN_COL_WIDTH.widest, cellRendererParams: { clamp: 4 } };
  if (isDateType(t)) {
    // Dates show MM/DD/YYYY (PT); hover gives the full PT date-time for timestamps.
    return { ...col, flex: 0, width: 140, minWidth: DEFAULT_COL_DEF.minWidth, cellRendererParams: { tooltip: (v) => (isEmpty(v) || t === "date" ? "" : formatDateTime(v)) } };
  }
  if (STATUS_KEYS.has(key)) return { ...col, flex: 0, width: 150, minWidth: DEFAULT_COL_DEF.minWidth };
  if (t === "number" || t === "int" || t === "boolean") return { ...col, flex: 0, width: 130, minWidth: DEFAULT_COL_DEF.minWidth };
  if (t === "userid") return { ...col, minWidth: MIN_COL_WIDTH.person };
  if (t === "userlist" || t === "locationlist") return { ...col, minWidth: MIN_COL_WIDTH.person };
  return col;
}

const RFITable = ({
  data,
  fields,
  lookups,
  onGridReadyApi,
  api,
  onToast,
  canDownload = true,
  emptyMessage,
  flagDefs,
  onOpenRfi,
  canEditInternal = false,
  readOnlyInternal = false,
  lastChange,
  onEditInternal,
  onRetryInternal,
  // auto-fill suggestions a person dismissed on one cell: (row, column, items) -> Promise
  onDismissSuggestions,
  onEditCut,
  backOnly = false,
  // the tally strip's filter: only these row ids (null = every row)
  idFilter = null,
  // live updates (plan 2026-12-06-cell-lock-live-updates.md): cells others edit, values that
  // just arrived, this tab's cell reservation and the table's one status line
  locks,
  flash,
  edits,
  canTakeOver = false,
  cellLock,
  lockEditing,
  onTakeOver,
  takeOverRef,
  onFlashExpire,
  onReviewInternal,
  announcement,
  // the view's Person labels ({id: {label, initials, status}}; people-directory Task 7)
  internalPeople,
  // the Person picker's people (people-directory Task 9): {people, canSeeInactive, canManage,
  // loading, error, reload, onOpenSetup}
  personPicker,
  // live presence (spec 2026-12-11-live-presence-design.md): the others in this view
  // (useLiveView's `presence`) and where this tab's focused cell is ({item, label, column})
  presence = null,
  onPresence,
  // where the ⓘ (help + row colours) and "Here now" go: an element on the page (the Show row),
  // null while it mounts (nothing shown), undefined = a strip above the grid
  toolsSlot,
}) => {
  const ui = useItemKind();
  const shownEmpty = emptyMessage ?? `No ${ui.countMany} in this list`;
  const getRowStyle = useMemo(() => (params) => rowTint(ui.kind, params.data), [ui.kind]);
  const [gridApi, setGridApi] = useState(null);
  const apiRef = useRef(null); // the same grid, at once (the state lands a render later)
  // "Back with NYA" toolbar filter and the tally strip's ids: external filters, so header
  // filters keep working with them. Re-filter only when one changed since the grid last
  // filtered: a re-filter closes an open editor, and the grid's arrival (gridApi set) is not a
  // change (it was created with these refs, so an Enter pressed meanwhile keeps its editor).
  const backOnlyRef = useRef(backOnly);
  const idSetRef = useRef(null);
  const filteredWith = useRef({ backOnly, idFilter: null });
  useEffect(() => {
    backOnlyRef.current = backOnly;
    idSetRef.current = idFilter ? new Set(idFilter.map(String)) : null;
    if (!gridApi || gridApi.isDestroyed()) return;
    const was = filteredWith.current;
    const ids = idFilter ?? null;
    if (was.backOnly === backOnly && was.idFilter === ids) return;
    filteredWith.current = { backOnly, idFilter: ids };
    gridApi.onFilterChanged();
  }, [gridApi, backOnly, idFilter]);

  const rootRef = useRef(null);
  const statusRef = useRef(null);
  // the open NYA editor: what it started from ({id, key, value, version}) and its reservation
  const editorBaseRef = useRef(null);
  const editorLockRef = useRef(null);
  // the names the grid last drew and sorted with; a re-sort they need while an editor is open
  const namesDrawn = useRef(lookups);
  const resortAfterEdit = useRef(false);
  // cells this tab just took over: editable here before the stream says so
  const claimed = useRef({});
  const lockedSaidAt = useRef(new Map());
  // how the next editor starts ({reason: click | key | typed | takeover, at}): an editor opened
  // by a click, Enter or F2 reserves its cell at the first input; typing or a take-over at once
  const startReason = useRef(null);
  // Double-click provenance: `clickSeq` counts first clicks (detail 1, native, at once);
  // `clickEdit` = the cell whose editor a first click opened (or whose shortened note it began
  // to load) and that click's number ({rowId, colId, seq}). A double-click whose first click is
  // that click opens the item and cancels the editor; one inside an editor opened before the
  // click pair selects text. `dblSeq` = the click pair a double-click already handled.
  const clickSeq = useRef(0);
  const clickEdit = useRef(null);
  const dblSeq = useRef(-1);
  const [takeOver, setTakeOver] = useState(null); // {row, column, lock} while the dialog asks
  const afterClose = useRef(null);
  const latest = useRef({});
  useEffect(() => {
    latest.current = { onToast, onTakeOver, cellLock, onFlashExpire };
  });

  // Others' cells: one generated style element (row-id / col-id selectors), so a presence
  // event restyles cells and never re-renders a row.
  const presenceStyle = useMemo(
    () => presenceCss(presence, { numberKey: ui.numberKey, locks, scope: "[data-presence-grid]" }),
    [presence, locks, ui.numberKey]
  );
  const barList = useMemo(() => barPeople(presence), [presence]);
  const describePresence = (p) => {
    const e = p.entry;
    const grid = gridApi && !gridApi.isDestroyed() ? gridApi : null;
    const node = e.item && grid ? grid.getRowNode(String(e.item)) : null;
    const inList = !!node && node.rowIndex != null;
    const col = e.where === "table" && e.column && grid ? grid.getColumn(e.column) : null;
    const columnName = col ? grid.getDisplayNameForColumn(col, null) : null;
    return { text: presenceTip({ name: p.name, you: p.you, label: e.label, noun: ui.noun, columnName, where: e.where, inList }), inList };
  };
  const goToPresence = (e) => {
    const grid = apiRef.current;
    if (!grid || grid.isDestroyed()) return;
    const node = grid.getRowNode(String(e.item));
    if (!node || node.rowIndex == null) return;
    const size = grid.paginationGetPageSize?.();
    if (size) grid.paginationGoToPage(Math.floor(node.rowIndex / size));
    grid.ensureNodeVisible(node);
    const colId = e.where === "panel" ? ui.numberKey : e.column;
    const shown = colId && grid.getColumn(colId) ? colId : null;
    if (shown) grid.ensureColumnVisible(shown);
    grid.flashCells(shown ? { rowNodes: [node], columns: [shown] } : { rowNodes: [node] });
  };
  const handleCellFocused = (e) => {
    if (!onPresence || e.rowPinned) return;
    const node = e.rowIndex == null || !e.column ? null : e.api.getDisplayedRowAtIndex(e.rowIndex);
    // no cell (focus cleared, the row gone on a reload): in the view, no cell
    if (!node?.data) return onPresence(null);
    const column = typeof e.column === "string" ? e.column : e.column.getColId?.();
    onPresence({ item: String(node.data.id), label: numberLabel(node.data, ui), column: column || null });
  };

  const handleGridReady = (params) => {
    apiRef.current = params.api;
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

  // The view's Person labels: cells read them from the grid context, the comparator through a
  // stable reader (sort time), so a label change never rebuilds the column definitions.
  const people = internalPeople ?? EMPTY_PEOPLE;
  const [peopleReader] = useState(latestReader);
  useEffect(() => {
    peopleReader.set(people);
  }, [peopleReader, people]);
  const getPeople = peopleReader.get;

  // Column widths are measured in the font the headers really render in: read from a drawn
  // header once the web fonts are in (until then the app's font stands in).
  const [headerFont, setHeaderFont] = useState(null);
  useEffect(() => {
    if (!gridApi) return undefined;
    let live = true;
    Promise.resolve(document.fonts?.ready).then(() => {
      const el = live ? rootRef.current?.querySelector(".ag-header-cell-text, .grid-header-text") : null;
      const font = el ? headerFontOf(el) : "";
      // a usable canvas font names a size and a family
      if (live && /\d+(\.\d+)?px\s+\S/.test(font)) setHeaderFont(font);
    });
    return () => {
      live = false;
    };
  }, [gridApi]);
  const measure = useMemo(() => headerTextMeasure(headerFont ?? undefined), [headerFont]);

  const colDefs = useMemo(() => {
    const fieldCols = enabledFields.map((f) => fieldColumn(f, lookups, canEditInternal, ui.kind, getPeople, measure));
    const topFlagBorder = (p) => {
      const top = topFlagDef(p.data, flagDefs);
      return top ? { borderLeft: "4px solid " + paletteEntry(top.color).marker } : null;
    };
    // #22: New / Updated and the highlights are compact tags under the number (RowMarks), so
    // the frozen pane is just the number column. The "New?" / "Highlights" columns stay defined
    // but hidden: their sort / filter models keep working by column id, and the highlight
    // chips above the table filter by highlight. A view without its number column shows them
    // as pinned columns, as before.
    const numberAt = fieldCols.findIndex((c) => c.field === ui.numberKey && c.pinned === "left");
    const merged = numberAt >= 0;
    if (merged) {
      const col = fieldCols[numberAt];
      fieldCols[numberAt] = {
        ...col,
        width: Math.max(140, col.minWidth),
        cellRendererParams: { ...col.cellRendererParams, marks: true, flagDefs },
        // a colDef cellStyle replaces the default one: keep its padding and wrapping
        cellStyle: (p) => ({ ...DEFAULT_COL_DEF.cellStyle, ...topFlagBorder(p) }),
        // the tags read other fields of the row (newState, flags, _backWithNya): an updated
        // row ("Mark all seen" clears newState) must redraw this cell even when its number is
        // unchanged, which AG Grid's value check alone would skip
        equals: () => false,
      };
    }
    // hide is explicit both ways: AG Grid keeps a column's earlier hidden state otherwise
    const placed = merged ? { hide: true } : { pinned: "left", hide: false };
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
      autoHeight: false,
      wrapText: false,
      ...placed,
      ...(merged ? {} : { cellStyle: topFlagBorder }),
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
        ...placed,
      });
    }
    cols.push(...fieldCols);
    return cols;
  }, [enabledFields, lookups, showFlags, flagDefs, canEditInternal, ui.kind, ui.numberKey, getPeople, measure]);

  // Open the editor of this RFI's cell, found by id (sort / filter may have moved its row).
  // These read the grid from a ref set as it becomes ready: a key handled (or a take over
  // answered) before the gridApi state lands must not find no grid and silently do nothing.
  const editCellOf = useCallback((row, column) => {
    const grid = apiRef.current;
    if (!grid || grid.isDestroyed()) return;
    const node = grid.getRowNode(String(row.id));
    if (!node || node.rowIndex == null) return;
    grid.ensureNodeVisible?.(node);
    grid.setFocusedCell(node.rowIndex, column.key);
    grid.startEditingCell({ rowIndex: node.rowIndex, colKey: column.key });
  }, []);
  const focusCellOf = useCallback((row, column) => {
    const grid = apiRef.current;
    if (!grid || grid.isDestroyed()) return;
    const node = grid.getRowNode(String(row.id));
    if (node && node.rowIndex != null) grid.setFocusedCell(node.rowIndex, column.key);
  }, []);
  // Take over (or continue here from my other tab): the server moves the cell to this tab, then
  // the editor opens on it. A refusal is said by the page (onTakeOver -> false).
  const runTakeOver = useCallback(
    async (row, column) => {
      const ok = await latest.current.onTakeOver?.(row, column);
      if (!ok) return false;
      const k = cellKey(row.id, column.key);
      claimed.current[k] = Date.now() + CLAIM_MS;
      refreshCellKeys(apiRef.current, [k]);
      startReason.current = { reason: "takeover", at: Date.now() };
      editCellOf(row, column);
      return true;
    },
    [claimed, editCellOf]
  );
  useEffect(() => {
    if (takeOverRef) takeOverRef.current = runTakeOver;
  }, [takeOverRef, runTakeOver]);
  const askTakeOver = useCallback((row, column, lock) => setTakeOver({ row, column, lock }), []);
  // The first input in the open editor (a keystroke, a paste, a person added): reserve its cell.
  const editorInput = useCallback(() => {
    const handle = editorLockRef.current;
    if (handle) latest.current.cellLock?.input?.(handle);
  }, []);
  // The commit barrier (keys): Tab / Enter while the first input's reservation is on its way
  // wait for the answer; then the editor saves with it (and Tab moves on). A refusal closes the
  // editor in the hook (the input is discarded, the toast says who edits).
  const lockBarrier = useCallback((p) => {
    const e = p.event;
    if (!p.editing || e?.type !== "keydown" || (e.key !== "Tab" && e.key !== "Enter") || !p.data) return false;
    const column = p.colDef?.context?.internal;
    const pending = column ? latest.current.cellLock?.lockPending?.(p.data.id, column.id) : null;
    if (!pending) return false;
    e.preventDefault?.();
    const grid = p.api;
    const rowId = String(p.data.id);
    const colId = p.column.getColId();
    const { key, shiftKey } = e;
    void pending.then((kind) => {
      if (kind === "refused" || grid.isDestroyed()) return;
      const open = grid.getEditingCells().some(
        (c) => c.column.getColId() === colId && String(grid.getDisplayedRowAtIndex(c.rowIndex)?.id) === rowId
      );
      if (!open) return;
      grid.stopEditing(false);
      if (key === "Tab") {
        if (shiftKey) grid.tabToPreviousCell();
        else grid.tabToNextCell();
      }
    });
    return true;
  }, []);
  const editHere = useCallback((row, column) => void runTakeOver(row, column), [runTakeOver]);

  const gridContext = useMemo(
    () => ({
      lookups, api, onToast, canDownload, flagDefs, canEditInternal, readOnlyInternal, lastChange, onRetryInternal,
      locks, flash, edits, canTakeOver, claimed, onAskTakeOver: askTakeOver, onEditHere: editHere, onReviewInternal,
      internalPeople: people, personPicker, onEditorInput: editorInput, lockBarrier, onDismissSuggestions,
    }),
    [lookups, api, onToast, canDownload, flagDefs, canEditInternal, readOnlyInternal, lastChange, onRetryInternal,
      locks, flash, edits, canTakeOver, claimed, askTakeOver, editHere, onReviewInternal, people, personPicker, editorInput, lockBarrier, onDismissSuggestions]
  );
  // Person labels changed (a merge, a people reload): redraw the Person columns only.
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    const columns = enabledFields.filter((f) => f.internal?.type === "person").map((f) => f.key);
    if (columns.length) gridApi.refreshCells({ columns, force: true });
  }, [gridApi, enabledFields, people]);
  const editableShown = canEditInternal && enabledFields.some((f) => f.internal && !f.notLoaded);

  // Editability reads the context: redraw NYA columns when who may edit changes.
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    const columns = enabledFields.filter((f) => f.internal).map((f) => f.key);
    if (columns.length) gridApi.refreshCells({ columns, force: true });
  }, [gridApi, enabledFields, readOnlyInternal, canTakeOver]);
  // "Changed by" tooltips, locks, held edits and updated marks: only the cells that changed.
  const seen = useRef({ lastChange: {}, locks: {}, flash: {}, edits: {} });
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    const prev = seen.current;
    const next = { lastChange: lastChange || {}, locks: locks || {}, flash: flash || {}, edits: edits || {} };
    seen.current = next;
    const keys = new Set([
      ...changedKeys(prev.lastChange, next.lastChange),
      ...changedKeys(prev.locks, next.locks),
      ...changedKeys(prev.flash, next.flash),
      ...changedKeys(prev.edits, next.edits),
    ]);
    refreshCellKeys(gridApi, [...keys]);
  }, [gridApi, lastChange, locks, flash, edits]);
  // Auto-fill suggestions ("+N") ride on the row (`_suggest`), not in the cell's value, and the
  // grid redraws a cell of an updated row only when its value changed: a dismiss (or a reload)
  // that changes only them would leave the "+N" drawn. Redraw the cells whose suggestions changed.
  const suggestSeen = useRef(new Map());
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    const prev = suggestSeen.current;
    const next = new Map();
    const keys = [];
    for (const r of data || []) {
      const id = String(r?.id);
      if (r?._suggest) next.set(id, r._suggest);
      if (prev.get(id) !== r?._suggest) for (const k of changedKeys(prev.get(id), r?._suggest)) keys.push(`${id}|${k}`);
    }
    suggestSeen.current = next;
    refreshCellKeys(gridApi, keys);
  }, [gridApi, data]);
  // The updated mark: redraw each marked cell when it starts to fade, then let it go.
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed() || !flash) return undefined;
    const timers = [];
    const now = Date.now();
    for (const [k, at] of Object.entries(flash)) {
      const fadeIn = at + FLASH_MS - now;
      const doneIn = at + FLASH_MS + FLASH_FADE_MS - now;
      if (fadeIn > 0) timers.push(setTimeout(() => refreshCellKeys(gridApi, [k]), fadeIn + 1));
      timers.push(
        setTimeout(() => {
          refreshCellKeys(gridApi, [k]);
          latest.current.onFlashExpire?.(k);
        }, Math.max(0, doneIn) + 1)
      );
    }
    return () => timers.forEach(clearTimeout);
  }, [gridApi, flash]);

  // One polite status line for the table: the hook's words (countdown, idle save) and a
  // teammate's change to the focused cell (never row by row: too noisy).
  const say = useCallback((text) => {
    if (statusRef.current && text) statusRef.current.textContent = text;
  }, []);
  useEffect(() => {
    if (announcement?.text) say(announcement.text);
  }, [announcement, say]);
  const focusRef = useRef(null); // {id, colId} of the focused cell, by RFI
  const flashSeen = useRef({});
  useEffect(() => {
    const prev = flashSeen.current;
    flashSeen.current = flash || {};
    const f = focusRef.current;
    if (!f || !flash || !gridApi || gridApi.isDestroyed()) return;
    const k = `${f.id}|${f.colId}`;
    if (!flash[k] || prev[k] === flash[k]) return;
    const name = gridApi.getColumn(f.colId)?.getColDef()?.context?.internal?.name;
    say(focusedChangeLine(name, lastChange?.[k]?.updatedBy));
  }, [flash, lastChange, gridApi, say]);

  // Focus follows the RFI, not the row index: a live value may re-sort or re-filter the rows.
  // The focused cell is read by RFI before the grid takes new rows (layout effects run before
  // the grid's own update), then put back on that RFI once the grid has re-sorted.
  useLayoutEffect(() => {
    if (!gridApi || gridApi.isDestroyed()) return;
    const f = gridApi.getFocusedCell();
    const node = f && f.rowIndex != null && !f.rowPinned ? gridApi.getDisplayedRowAtIndex(f.rowIndex) : null;
    const colId = f?.column?.getColId?.();
    focusRef.current = node?.id != null && colId ? { id: node.id, colId, rowIndex: f.rowIndex } : null;
  }, [gridApi, data, flash]);
  const handleModelUpdated = (e) => {
    const f = focusRef.current;
    const grid = e.api;
    if (!f || grid.isDestroyed?.()) return;
    if (grid.getEditingCells?.().length) return; // the grid keeps an open editor on its row
    const focused = grid.getFocusedCell?.();
    // only when the rows moved under the focus (the user didn't move it meanwhile)
    if (!focused || focused.rowIndex !== f.rowIndex || focused.column?.getColId?.() !== f.colId) return;
    const node = grid.getRowNode(f.id);
    if (!node || node.rowIndex == null || node.rowIndex === focused.rowIndex) return;
    focusRef.current = { ...f, rowIndex: node.rowIndex };
    grid.setFocusedCell(node.rowIndex, f.colId);
  };


  // readOnlyEdit: the grid never writes into the row (the rows are also the cached copy); the
  // value goes to the hook, which keeps it as a pending edit until the server settles it.
  const handleEditRequest = (e) => {
    const column = e.colDef?.context?.internal;
    if (!column || !e.data) return;
    const value = fromEditor(column, e.newValue);
    // the value and version the editor opened with: a live update meanwhile changes e.data,
    // and saving against that would skip the conflict check (typed text over a teammate's)
    const opened = editorBaseRef.current;
    const base = opened && opened.id === e.data.id && opened.key === column.key ? opened : null;
    if (sameInternalValue((base ? base.value : e.oldValue) ?? null, value)) return;
    const baseOpts = base ? { baseVersion: base.version, baseValue: base.value } : {};
    // the person picker says when an added person is inactive (a PM / Admin chose to show them)
    const allowInactive = column.type === "person" && e.newValue?.allowInactive ? { allowInactive: true } : {};
    const row = e.data;
    // the commit barrier (saves): the first input's reservation is still on its way -> the save
    // waits for it; a refusal drops it (the input is discarded, the hook says who edits)
    const waiting = cellLock?.whenLocked?.(row.id, column.id);
    if (waiting) {
      void waiting.then((ans) => {
        if (ans?.kind !== "refused") onEditInternal?.(row, column, value, { ...baseOpts, ...(ans?.options || {}), ...allowInactive });
      });
      return;
    }
    // a save with this tab's reservation: the server frees the cell with it
    const lockOpts = cellLock?.saveOptions ? cellLock.saveOptions(row.id, column.id) : null;
    onEditInternal?.(row, column, value, { ...baseOpts, ...(lockOpts || {}), ...allowInactive });
  };
  // The editor opened (the grid allowed it): reserve the cell; nothing waits on that.
  const handleEditingStarted = (e) => {
    const column = e.colDef?.context?.internal;
    if (!column || !e.data) return;
    editorBaseRef.current = {
      id: e.data.id,
      key: column.key,
      value: e.data[column.key] ?? null,
      version: e.data._internal?.[column.key] ?? null,
    };
    const lock = latest.current.cellLock;
    const started = startReason.current;
    startReason.current = null;
    if (!lock?.begin) return;
    const fresh = started && Date.now() - started.at < START_REASON_MS;
    const atOnce = fresh && (started.reason === "typed" || started.reason === "takeover");
    const gridApi2 = e.api;
    editorLockRef.current = lock.begin({
      row: e.data,
      column,
      ...(atOnce ? {} : { lockOn: "input" }),
      readEditorValue: () => {
        const inst = gridApi2.getCellEditorInstances?.({ rowNodes: [e.node], columns: [e.column] })?.[0];
        return inst ? fromEditor(column, inst.getValue()) : undefined;
      },
      cancelEditor: () => gridApi2.stopEditing(true),
      commitEditor: () => gridApi2.stopEditing(false),
      editorEl: () => editorElement(rootRef.current),
    });
  };
  const handleEditingStopped = (e) => {
    // Tab / Enter navigation opens the next editor before this (async) event arrives: re-sort
    // only once no editor is open, else the pending sort waits for that editor's stop.
    if (resortAfterEdit.current && !e.api.isDestroyed() && e.api.getEditingCells().length === 0) {
      resortAfterEdit.current = false;
      e.api.onSortChanged(); // names that arrived while the editor was open
    }
    const column = e.colDef?.context?.internal;
    if (!column) return;
    // the editor's base ends with it: a later "+N" add (no editor) must save against the row's
    // current version, not this one. Only this cell's: Tab may have opened the next already.
    const base = editorBaseRef.current;
    if (base && base.id === e.data?.id && base.key === column.key) editorBaseRef.current = null;
    const handle = editorLockRef.current;
    editorLockRef.current = null;
    latest.current.cellLock?.end?.(handle ?? undefined);
  };
  // Someone else edits this cell: say who (toast only, at most once per cell every 5 s).
  const sayLocked = (params, lock) => {
    const k = cellKey(params.data.id, params.colDef.field);
    const now = Date.now();
    if (now - (lockedSaidAt.current.get(k) ?? -Infinity) < LOCKED_TOAST_EVERY_MS) return;
    lockedSaidAt.current.set(k, now);
    const column = params.colDef.context.internal;
    if (lock.otherTab && !lock.saving) {
      latest.current.onToast?.(OTHER_TAB_TOAST, "info", { action: { label: EDIT_HERE, onClick: () => editHere(params.data, column) } });
    } else {
      latest.current.onToast?.(lockedToast(lock.name), "info");
    }
  };
  const lockedCell = (params) =>
    !!params.data && !!params.colDef?.context?.internal && !!params.context?.canEditInternal ? cellLockOf(params) : null;

  // Names arrive in the background: redraw cells (incl. response authors) when they change, and
  // re-sort, since columns sort by the shown names. Only on a change since the grid last drew
  // them (its arrival is not one), and the re-sort waits for an open editor: it would close it.
  useEffect(() => {
    if (!gridApi || gridApi.isDestroyed() || namesDrawn.current === lookups) return;
    namesDrawn.current = lookups;
    gridApi.refreshCells({ force: true });
    if (gridApi.getEditingCells().length > 0) resortAfterEdit.current = true;
    else gridApi.onSortChanged();
  }, [gridApi, lookups]);

  // Enter on a focused source cell or a double-click anywhere opens the RFI; Previous / Next
  // follow the shown order.
  const openRow = (params) => onOpenRfi?.(params.data, displayedRows(params.api));
  // A cut note: read its whole text first (the page opens the editor once it lands).
  const editCut = (params) => {
    if (!params.colDef?.context?.internal || !cutEditable(params)) return false;
    onEditCut?.(params.data, params.colDef.context.internal);
    return true;
  };
  // One click on an editable NYA cell edits it in place (a Choice / Yes-No list opens at once; a
  // cut note reads its whole text first); a click anywhere else only selects. Decided by the
  // clicked column, never by the click's DOM target: the grid hands this event over a turn
  // later, when an editor may have replaced that target (the traced double-click bug).
  // The second click of a double-click (detail 2) never starts one.
  const handleCellClicked = (params) => {
    const e = params.event;
    if (!params.data || !params.colDef?.context?.internal || !params.node) return;
    if ((e?.detail ?? 0) > 1 || isControlClick(e) || isSelectingText()) return;
    if (dblSeq.current === clickSeq.current) return; // its double-click came first: no editor
    const grid = params.api;
    if (grid.isDestroyed?.()) return;
    const colId = params.column.getColId();
    if (grid.getEditingCells().some((c) => c.rowIndex === params.node.rowIndex && c.column.getColId() === colId)) return;
    const opened = { rowId: String(params.data.id), colId, seq: clickSeq.current };
    if (editCut(params)) {
      clickEdit.current = opened; // its editor opens once the whole text is in
      return;
    }
    if (!internalEditable(params)) return;
    clickEdit.current = opened;
    startReason.current = { reason: "click", at: Date.now() };
    const type = params.colDef.context.internal.type;
    // a select editor started by Enter shows its list at once (AG Grid's SelectCellEditor)
    const key = type === "choice" || type === "yesno" ? { key: "Enter" } : {};
    grid.startEditingCell({ rowIndex: params.node.rowIndex, colKey: colId, ...key });
  };
  const handleCellKeyDown = (params) => {
    const e = params.event;
    // a cell someone else is editing: its edit keys say who; Enter never opens the RFI here
    if (e && isEditKey(e) && !(params.api.getEditingCells?.().length > 0)) {
      const lock = lockedCell(params);
      if (lock) {
        if (!e.defaultPrevented) {
          e.preventDefault();
          sayLocked(params, lock);
        }
        return;
      }
    }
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
    if (!onOpenRfi) return;
    e.preventDefault();
    openRow(params);
  };
  // A double-click anywhere on a row opens the item: an editor its first click just opened is
  // cancelled first (nothing saved; it reserved nothing). A native listener, so a double-click
  // that lands in that editor (inline or the grid's popup layer) counts too.
  useEffect(() => {
    const root = rootRef.current;
    if (!root || !onOpenRfi) return undefined;
    const onDoubleClick = (e) => {
      const grid = apiRef.current;
      if (!grid || grid.isDestroyed()) return;
      const target = e.target instanceof Element ? e.target : e.target?.parentElement;
      if (!target || target.closest(".ag-header")) return;
      const editing = grid.getEditingCells?.()[0] ?? null;
      const editingNode = editing ? grid.getDisplayedRowAtIndex(editing.rowIndex) : null;
      const inEditor = !!editing && !!target.closest(".ag-popup-editor, .ag-cell-inline-editing, .ag-popup");
      const opened = clickEdit.current;
      dblSeq.current = clickSeq.current;
      // the editor was opened by this double-click's own first click (by provenance, not time)
      const justOpened =
        !!editing && !!opened && opened.seq === clickSeq.current &&
        opened.rowId === String(editingNode?.id) && opened.colId === editing.column.getColId();
      let rowId;
      if (inEditor) {
        if (!justOpened) return; // inside an editor open before the click pair: selecting text
        rowId = opened.rowId;
      } else {
        if (isControlClick(e)) return;
        rowId = target.closest(".ag-row[row-id]")?.getAttribute("row-id") ?? null;
      }
      const node = rowId != null ? grid.getRowNode(rowId) : null;
      if (!node?.data) return;
      if (justOpened) grid.stopEditing(true);
      clickEdit.current = null;
      onOpenRfi(node.data, displayedRows(grid));
    };
    // count first clicks as they happen (the grid's cellClicked comes a turn later)
    const onClick = (e) => {
      if ((e.detail ?? 0) <= 1) clickSeq.current += 1;
    };
    root.addEventListener("click", onClick, true);
    root.addEventListener("dblclick", onDoubleClick);
    return () => {
      root.removeEventListener("click", onClick, true);
      root.removeEventListener("dblclick", onDoubleClick);
    };
  }, [onOpenRfi]);
  // The first input in the open editor reserves its cell (the Person picker says so itself).
  useEffect(() => {
    const root = rootRef.current;
    if (!root) return undefined;
    const onInput = (e) => {
      const el = editorElement(root);
      if (el && e.target instanceof Node && el.contains(e.target)) editorInput();
    };
    // how the next editor starts: typed (reserve at once) or a key like Enter / F2
    const onKeyDown = (e) => {
      const grid = apiRef.current;
      if (!grid || grid.isDestroyed() || grid.getEditingCells().length) return;
      startReason.current = { reason: isTypingKey(e) ? "typed" : "key", at: Date.now() };
    };
    const types = ["input", "paste", "compositionstart"];
    for (const t of types) root.addEventListener(t, onInput, true);
    root.addEventListener("keydown", onKeyDown, true);
    return () => {
      for (const t of types) root.removeEventListener(t, onInput, true);
      root.removeEventListener("keydown", onKeyDown, true);
    };
  }, [editorInput]);

  // external filters ("Back with NYA", the tally strip's ids): header filters keep working
  const isExternalFilterPresent = useMemo(() => () => backOnlyRef.current || !!idSetRef.current, []);
  const passesExternalFilter = useMemo(
    () => (node) =>
      (!backOnlyRef.current || !!node.data?._backWithNya) && (!idSetRef.current || idSetRef.current.has(String(node.data?.id))),
    []
  );
  const overlay = useMemo(
    () => `<span style="color:#64748b;font-size:14px">${escapeHtml(shownEmpty)}</span>`,
    [shownEmpty]
  );

  const tools = (
    <>
      <TableInfo help={onOpenRfi ? (editableShown ? editHelp(ui.kind) : readHelp(ui.kind)) : null} legend={legendFor(ui, data)} />
      <PresenceBar people={barList} describe={describePresence} onPick={goToPresence} />
    </>
  );

  return (
    <div className="flex h-full flex-col">
      {toolsSlot === undefined ? (
        <div className="flex shrink-0 flex-wrap items-center gap-x-5 gap-y-1 border-b border-slate-100 px-4 pb-1.5 text-xs text-slate-600">
          {tools}
        </div>
      ) : toolsSlot ? (
        createPortal(tools, toolsSlot)
      ) : null}

      <div ref={rootRef} data-presence-grid="" className="min-h-0 w-full flex-1 overflow-hidden">
        {presenceStyle ? <style data-presence="">{presenceStyle}</style> : null}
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
          getRowClass={getRowClass}
          onGridReady={handleGridReady}
          onCellClicked={handleCellClicked}
          onCellFocused={handleCellFocused}
          onCellFocusCleared={() => onPresence?.(null)}
          onCellKeyDown={handleCellKeyDown}
          suppressClickEdit={true}
          context={gridContext}
          overlayNoRowsTemplate={overlay}
          readOnlyEdit={true}
          onCellEditRequest={handleEditRequest}
          onCellEditingStarted={handleEditingStarted}
          onCellEditingStopped={handleEditingStopped}
          onModelUpdated={handleModelUpdated}
          isExternalFilterPresent={isExternalFilterPresent}
          doesExternalFilterPass={passesExternalFilter}
          stopEditingWhenCellsLoseFocus={true}
        />
      </div>
      <span ref={statusRef} role="status" data-table-status="" className="sr-only" />
      <IdleCountdown editing={lockEditing} />
      <TakeOverDialog
        open={!!takeOver}
        name={takeOver?.lock?.name}
        onConfirm={() => {
          const t = takeOver;
          afterClose.current = { ...t, take: true };
          setTakeOver(null);
          void runTakeOver(t.row, t.column);
        }}
        onCancel={() => {
          afterClose.current = takeOver;
          setTakeOver(null);
        }}
        onCloseAutoFocus={(e) => {
          // the cell that opened it was redrawn meanwhile: focus goes back by RFI, not by index
          e.preventDefault();
          const t = afterClose.current;
          afterClose.current = null;
          if (t && !t.take) focusCellOf(t.row, t.column);
        }}
      />
    </div>
  );
};

export default RFITable;
