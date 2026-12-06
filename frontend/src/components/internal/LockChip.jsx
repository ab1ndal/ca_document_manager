import React from "react";
import { Lock } from "lucide-react";
import {
  EDIT_HERE,
  EDIT_HERE_HINT,
  OTHER_TAB_LINE,
  TAKE_OVER,
  TAKE_OVER_HINT,
  editingLine,
  editingTip,
  savingLine,
} from "@/lib/cellLocks";

/**
 * The line under an NYA cell (or panel field) someone else is editing: a lock icon and the
 * holder's name, in normal flow like the "Saving…" line (rows grow once; an overlay would hide
 * the clamped text). Screen readers get one full sentence with the keyboard hint; the mouse
 * button ("Take over editing" / "Edit here") is out of the tab order in the grid (Enter on the
 * cell does the same) and never opens the row.
 *
 * `lock` = {name, otherTab, saving?}; `canTakeOver` = the user may take over someone else's cell;
 * `onAction` = take over / edit here; `inGrid` = false in the detail panel (a normal button).
 */
export default function LockChip({ lock, canTakeOver = false, onAction, inGrid = true, id }) {
  if (!lock) return null;
  const saving = !!lock.saving;
  const otherTab = !saving && !!lock.otherTab;
  const text = saving ? savingLine(lock.name) : otherTab ? OTHER_TAB_LINE : editingLine(lock.name);
  const tip = saving || otherTab ? `${text}.` : editingTip(lock.name);
  const action = !onAction || saving ? null : otherTab ? EDIT_HERE : canTakeOver ? TAKE_OVER : null;
  const hint = inGrid && action ? (otherTab ? EDIT_HERE_HINT : TAKE_OVER_HINT) : "";
  const sentence = hint ? `${tip} ${hint}.` : tip;
  return (
    <div
      id={id}
      title={sentence}
      className="mt-1 flex max-w-full flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded bg-amber-50 px-1.5 py-0.5 text-xs leading-4 text-slate-700"
    >
      <Lock className="h-3 w-3 shrink-0 text-amber-700" aria-hidden="true" />
      <span className="min-w-0 truncate" aria-hidden="true">
        {text}
      </span>
      <span className="sr-only">{sentence}</span>
      {action ? (
        <button
          type="button"
          tabIndex={inGrid ? -1 : undefined}
          className="rounded-sm font-semibold text-sky-800 underline underline-offset-2 hover:text-sky-950 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
          onClick={(e) => {
            e.stopPropagation();
            onAction();
          }}
        >
          {action}
        </button>
      ) : null}
    </div>
  );
}
