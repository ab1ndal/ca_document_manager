import React from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

const KIND = {
  info: "border-slate-200 bg-white text-slate-800",
  success: "border-emerald-200 bg-emerald-50 text-emerald-900",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
  error: "border-rose-200 bg-rose-50 text-rose-900",
};

// A toast is held while the pointer is over it or focus is inside it; let go once both left.
function holdOn(e, id, onHold, why) {
  e.currentTarget.dataset[why] = "1";
  onHold(id, true);
}
function holdOff(e, id, onHold, why) {
  const el = e.currentTarget;
  delete el.dataset[why];
  if (!el.dataset.hover && !el.dataset.focus) onHold(id, false);
}

/**
 * Bottom-right stack of short, self-dismissing messages (state lives in MainPage).
 * `inline`: rendered in flow inside a modal sheet instead (outside it, a modal hides the
 * messages from screen readers). The live region stays mounted while empty: screen readers only
 * announce changes to a region that already exists, so the first message would be lost.
 * A toast with `action` ({label, onClick, ariaLabel?}) shows it as a button (e.g. Undo); using
 * it also dismisses the toast. `onHold(id, held)` (useToast's `holdToast`): the toast's timer
 * stops while the pointer is over it or focus is inside it.
 */
export default function Toaster({ toasts, onDismiss, inline = false, onHold }) {
  return (
    <div
      className={cn(
        "flex flex-col gap-2",
        inline
          ? "shrink-0 px-6 [&:not(:empty)]:py-2"
          : "pointer-events-none fixed bottom-4 right-4 z-[100] w-[360px] max-w-[calc(100vw-2rem)]"
      )}
      aria-live="polite"
    >
      {toasts.map((t) => (
        <div
          key={t.id}
          onMouseEnter={onHold ? (e) => holdOn(e, t.id, onHold, "hover") : undefined}
          onMouseLeave={onHold ? (e) => holdOff(e, t.id, onHold, "hover") : undefined}
          onFocus={onHold ? (e) => holdOn(e, t.id, onHold, "focus") : undefined}
          onBlur={onHold ? (e) => !e.currentTarget.contains(e.relatedTarget) && holdOff(e, t.id, onHold, "focus") : undefined}
          role={t.kind === "error" ? "alert" : "status"}
          className={cn("pointer-events-auto flex items-start gap-3 rounded-xl border px-4 py-3 text-sm", inline ? "shadow-sm" : "shadow-lg", KIND[t.kind] || KIND.info)}
        >
          <p className="flex-1">{t.message}</p>
          {t.action ? (
            <button
              type="button"
              className="-my-0.5 shrink-0 rounded-sm px-1 py-0.5 font-semibold underline decoration-current/40 underline-offset-2 hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
              onClick={() => {
                onDismiss(t.id);
                t.action.onClick();
              }}
              aria-label={t.action.ariaLabel || undefined}
            >
              {t.action.label}
            </button>
          ) : null}
          <button type="button" className="rounded-sm text-slate-500 hover:text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600" onClick={() => onDismiss(t.id)} aria-label="Dismiss message">
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      ))}
    </div>
  );
}
