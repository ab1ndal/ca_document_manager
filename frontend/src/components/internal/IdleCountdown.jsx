import React from "react";
import { createPortal } from "react-dom";
import { countdownText } from "@/lib/cellLocks";

// Every grid editor type lands in one of these: inline editors in the editing cell, Notes in
// AG Grid's popup (which has no footer slot of its own).
const EDITOR = ".ag-popup-editor, .ag-cell-inline-editing, .ag-cell-edit-wrapper";
const GAP = 4;

function findAnchor(anchor) {
  try {
    const el = typeof anchor === "function" ? anchor() : anchor;
    if (el) return el;
  } catch {
    // fall back to the grid's editor
  }
  if (typeof document === "undefined") return null;
  return document.querySelector(".ag-popup-editor") || document.querySelector(EDITOR);
}

/**
 * "Saving in 20 s. Press any key to keep editing." under the open editor while the holder pauses
 * (10-30 s idle; `editing.phase === "warning"`). One placement for every editor: a fixed portal
 * just under the editor's box, never catching clicks. Silent: the table's status line announces
 * 20, 10 and 5 s (useCellLock's `onAnnounce`), so screen readers hear it once.
 *
 * `editing` = useCellLock's {phase, secondsLeft}; `anchor` = the element (or a function) to sit
 * under, else the grid's open editor.
 */
export default function IdleCountdown({ editing, anchor }) {
  const warning = editing?.phase === "warning" && Number.isFinite(editing?.secondsLeft);
  // read where the editor is on every render (each second while counting): it may scroll
  const el = warning ? findAnchor(anchor) : null;
  const r = el?.getBoundingClientRect?.();
  const box = r ? { top: Math.round(r.bottom + GAP), left: Math.round(r.left) } : null;
  const seconds = editing?.secondsLeft;
  if (!warning || !box || typeof document === "undefined") return null;
  return createPortal(
    <div
      data-idle-countdown=""
      aria-hidden="true"
      style={{ top: `${box.top}px`, left: `${box.left}px` }}
      className="pointer-events-none fixed z-[60] max-w-xs rounded-md border border-amber-300 bg-amber-50 px-2 py-1 text-xs font-medium leading-4 text-slate-800 shadow-sm tabular-nums"
    >
      {countdownText(seconds)}
    </div>,
    document.body
  );
}
