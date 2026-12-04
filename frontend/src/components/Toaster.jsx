import React from "react";
import { X } from "lucide-react";
import { cn } from "@/lib/utils";

const KIND = {
  info: "border-slate-200 bg-white text-slate-800",
  success: "border-emerald-200 bg-emerald-50 text-emerald-900",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
  error: "border-rose-200 bg-rose-50 text-rose-900",
};

/**
 * Bottom-right stack of short, self-dismissing messages (state lives in MainPage).
 * `inline`: rendered in flow inside a modal sheet instead (outside it, a modal hides the
 * messages from screen readers). The live region stays mounted while empty: screen readers only
 * announce changes to a region that already exists, so the first message would be lost.
 */
export default function Toaster({ toasts, onDismiss, inline = false }) {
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
          role={t.kind === "error" ? "alert" : "status"}
          className={cn("pointer-events-auto flex items-start gap-3 rounded-xl border px-4 py-3 text-sm", inline ? "shadow-sm" : "shadow-lg", KIND[t.kind] || KIND.info)}
        >
          <p className="flex-1">{t.message}</p>
          <button type="button" className="rounded-sm text-slate-500 hover:text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600" onClick={() => onDismiss(t.id)} aria-label="Dismiss message">
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      ))}
    </div>
  );
}
