import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import { Trash2 } from "lucide-react";
import { HOLD_KEYS, HOLD_MS, HOLD_WORDS } from "@/lib/holdToConfirm";
import { cn } from "@/lib/utils";

/**
 * A button that fires only after a continuous hold of `duration` ms: pointer down, or Space /
 * Enter held down. Releasing early (pointer up / leaving the button / key up / window blur)
 * cancels. A fill sweeps across while held; a polite live region says what is happening.
 * A plain click does nothing but explain itself.
 */
export default function HoldToConfirmButton({ onConfirm, duration = HOLD_MS, disabled = false, children }) {
  const hintId = useId();
  const [holding, setHolding] = useState(false);
  const [live, setLive] = useState("");
  const timer = useRef(null);
  const fired = useRef(false);

  const stop = useCallback(
    (early) => {
      if (timer.current === null) return;
      clearTimeout(timer.current);
      timer.current = null;
      setHolding(false);
      if (early) setLive(HOLD_WORDS.released);
    },
    []
  );

  const start = useCallback(() => {
    if (disabled || timer.current !== null || fired.current) return;
    setHolding(true);
    setLive(HOLD_WORDS.holding);
    timer.current = setTimeout(() => {
      timer.current = null;
      fired.current = true;
      setHolding(false);
      setLive(HOLD_WORDS.done);
      // once `onConfirm` settled (e.g. a failed request), another hold may fire again
      let result;
      try {
        result = onConfirm();
      } catch {
        result = null;
      }
      Promise.resolve(result)
        .catch(() => {})
        .finally(() => {
          fired.current = false;
        });
    }, duration);
  }, [disabled, duration, onConfirm]);

  useEffect(() => {
    const blur = () => stop(true);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("blur", blur);
      if (timer.current !== null) clearTimeout(timer.current);
    };
  }, [stop]);

  return (
    <div className="flex flex-col items-stretch gap-1.5 sm:items-end">
      <button
        type="button"
        disabled={disabled}
        aria-describedby={hintId}
        data-holding={holding || undefined}
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.currentTarget.setPointerCapture?.(e.pointerId);
          start();
        }}
        onPointerUp={() => stop(true)}
        onPointerCancel={() => stop(true)}
        onLostPointerCapture={() => stop(true)}
        onKeyDown={(e) => {
          if (!HOLD_KEYS.has(e.key)) return;
          e.preventDefault(); // no click from Space / Enter: only the hold counts
          if (!e.repeat) start();
        }}
        onKeyUp={(e) => {
          if (HOLD_KEYS.has(e.key)) stop(true);
        }}
        onClick={(e) => {
          e.preventDefault();
          if (timer.current === null && !fired.current) setLive(HOLD_WORDS.hint);
        }}
        onContextMenu={(e) => e.preventDefault()} // touch long-press must not open a menu
        className={cn(
          "relative isolate inline-flex h-10 min-w-44 touch-none select-none items-center justify-center gap-2 overflow-hidden rounded-md px-4",
          "border border-rose-600 bg-white text-sm font-medium text-rose-700 shadow-sm",
          "transition-colors duration-150 hover:bg-rose-50",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-500 focus-visible:ring-offset-2",
          "disabled:cursor-not-allowed disabled:opacity-60",
          "data-[holding]:text-white"
        )}
      >
        <span
          aria-hidden="true"
          className="absolute inset-0 -z-10 origin-left bg-rose-600"
          style={{
            transform: holding ? "scaleX(1)" : "scaleX(0)",
            // linear while held (it is the clock); quick ease-out back when let go
            transition: holding
              ? `transform ${duration}ms linear`
              : "transform 220ms cubic-bezier(0.16, 1, 0.3, 1)",
          }}
        />
        <Trash2 aria-hidden="true" className="size-4" />
        {children}
      </button>
      <p id={hintId} className="text-xs text-slate-500">{HOLD_WORDS.hint}</p>
      <p role="status" aria-live="polite" className="sr-only">
        {live}
      </p>
    </div>
  );
}
