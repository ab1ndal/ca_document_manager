import React from "react";
import { AlertTriangle, ArrowDown, ArrowUp, Copy, Pencil, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { paletteEntry } from "@/lib/highlightPalette";
import { ruleActions } from "@/lib/highlightRules";
import { cn } from "@/lib/utils";

/*
 * The project's highlight rules in priority order (first = shown first on a row). Rows come
 * from ruleRows(); every control is rendered only when ruleActions() offers it, so a reader
 * without edit_rules sees names, colors, summaries and who changed what, nothing to press.
 * Reordering is by Move up / Move down buttons (keyboard-first; no drag).
 *
 *   rows        ruleRows(payload)
 *   busyId      id of the row whose action is running (its controls are disabled)
 *   moving      a list action is running: every Move button waits (one reorder at a time)
 *   editingId   id of the rule open in the editor (row marked "Editing")
 *   onMove(index, to) / onToggle(row) / onEdit(row, opener) / onDuplicate(row, opener) / onDelete(row)
 */

/** The rule's color as the table shows it: a dot in the chip colors, plus the color's name. */
export function RuleChip({ name, color, className }) {
  const c = paletteEntry(color);
  return (
    <span
      title={`Highlight: ${name}`}
      style={{ background: c.chip.bg, color: c.chip.text, borderColor: c.chip.border }}
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold leading-tight",
        className
      )}
    >
      <span aria-hidden="true" className="h-2 w-2 shrink-0 rounded-full" style={{ background: c.marker }} />
      <span className="min-w-0 truncate">{name}</span>
    </span>
  );
}

/** On/off switch for one rule (a native button with role="switch"). */
function EnabledSwitch({ row, disabled, onToggle }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={row.enabled}
      aria-label={`Use "${row.name}"`}
      disabled={disabled}
      onClick={() => onToggle(row)}
      className="group inline-flex shrink-0 items-center gap-2 rounded-full text-xs font-medium text-slate-600 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600 disabled:opacity-50"
    >
      <span
        aria-hidden="true"
        className={cn(
          "relative inline-flex h-5 w-9 items-center rounded-full border transition-colors duration-150",
          row.enabled ? "border-sky-700 bg-sky-700" : "border-slate-300 bg-slate-200"
        )}
      >
        <span
          className={cn(
            "h-4 w-4 rounded-full bg-white shadow-sm transition-transform duration-150 ease-out motion-reduce:transition-none",
            row.enabled ? "translate-x-4" : "translate-x-0.5"
          )}
        />
      </span>
      <span className="w-6 text-left">{row.enabled ? "On" : "Off"}</span>
    </button>
  );
}

// `waiting`: another action is running - the button keeps focus (a moved row's arrow stays
// focused) but does nothing until it ends.
function IconAction({ label, onClick, disabled, waiting = false, children, dataKey }) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      className="h-8 w-8 text-slate-600 hover:text-slate-900"
      aria-label={label}
      title={label}
      disabled={disabled}
      aria-disabled={waiting || undefined}
      onClick={waiting ? undefined : onClick}
      data-focus-key={dataKey}
    >
      {children}
    </Button>
  );
}

export default function RuleList({ rows, busyId = null, moving = false, editingId = null, onMove, onToggle, onEdit, onDuplicate, onDelete }) {
  const count = rows.length;
  return (
    <ol className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200" aria-label="Highlight rules, first is shown first">
      {rows.map((row, i) => {
        const can = ruleActions(row, i, count);
        const busy = busyId === row.id;
        const editing = editingId === row.id;
        return (
          <li
            key={row.id}
            className={cn(
              "flex flex-col gap-2 px-4 py-3.5 transition-colors sm:flex-row sm:items-start sm:gap-4",
              editing ? "bg-sky-50/70" : "bg-white",
              !row.enabled && !editing && "bg-slate-50/60"
            )}
            aria-busy={busy || undefined}
          >
            <div className="flex shrink-0 items-center gap-1 sm:pt-0.5">
              <span
                className="w-6 text-right text-sm font-semibold text-slate-500 tabular-nums"
                aria-label={`Priority ${i + 1} of ${count}`}
              >
                {i + 1}
              </span>
              {can.moveUp || can.moveDown ? (
                <span className="flex flex-col">
                  <IconAction
                    label={`Move "${row.name}" up`}
                    disabled={!can.moveUp}
                    waiting={moving}
                    onClick={() => onMove(i, i - 1)}
                    dataKey={`${i}:up`}
                  >
                    <ArrowUp aria-hidden="true" />
                  </IconAction>
                  <IconAction
                    label={`Move "${row.name}" down`}
                    disabled={!can.moveDown}
                    waiting={moving}
                    onClick={() => onMove(i, i + 1)}
                    dataKey={`${i}:down`}
                  >
                    <ArrowDown aria-hidden="true" />
                  </IconAction>
                </span>
              ) : null}
            </div>

            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
                <h4 className={cn("min-w-0 text-sm font-semibold text-slate-900", !row.enabled && "text-slate-600")}>
                  <RuleChip name={row.name} color={row.color} className={cn(!row.enabled && "opacity-60")} />
                </h4>
                <span className="text-xs text-slate-500">{row.colorName}</span>
                {!row.enabled && !can.toggle ? (
                  <span className="rounded-full border border-slate-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-600">
                    Off
                  </span>
                ) : null}
                {editing ? (
                  <span className="rounded-full border border-sky-200 bg-white px-2 py-0.5 text-[11px] font-semibold text-sky-800">
                    Editing
                  </span>
                ) : null}
              </div>
              {row.summary ? (
                <p className={cn("mt-1.5 text-sm text-pretty", row.enabled ? "text-slate-700" : "text-slate-500")}>{row.summary}</p>
              ) : null}
              {row.warnings.map((w) => (
                <p key={w} className="mt-1.5 flex items-start gap-1.5 text-sm text-pretty text-amber-900">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" aria-hidden="true" />
                  {w}
                </p>
              ))}
              {row.changedText ? <p className="mt-1.5 text-xs text-slate-500">{row.changedText}</p> : null}
            </div>

            {can.toggle || can.edit || can.duplicate || can.remove ? (
              <div className="flex shrink-0 flex-wrap items-center gap-1 sm:pt-0.5">
                {can.toggle ? <EnabledSwitch row={row} disabled={busy} onToggle={onToggle} /> : null}
                <span className="mx-1 hidden h-5 w-px bg-slate-200 sm:block" aria-hidden="true" />
                {can.edit ? (
                  <IconAction label={`Edit "${row.name}"`} disabled={busy} onClick={(e) => onEdit(row, e.currentTarget)} dataKey={`${i}:edit`}>
                    <Pencil aria-hidden="true" />
                  </IconAction>
                ) : null}
                {can.duplicate ? (
                  <IconAction label={`Duplicate "${row.name}"`} disabled={busy} onClick={(e) => onDuplicate(row, e.currentTarget)}>
                    <Copy aria-hidden="true" />
                  </IconAction>
                ) : null}
                {can.remove ? (
                  <IconAction label={`Delete "${row.name}"`} disabled={busy} onClick={() => onDelete(row)}>
                    <Trash2 aria-hidden="true" className="text-rose-700" />
                  </IconAction>
                ) : null}
              </div>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}
