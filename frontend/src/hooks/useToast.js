import { useCallback, useEffect, useRef, useState } from "react";

export const TOAST_MS = 6000;
export const ERROR_TOAST_MS = 12000; // errors stay long enough to read and act on
export const ACTION_TOAST_MS = 10000; // a toast with an action (Undo) stays long enough to use it
export const MAX_TOASTS = 4;

/** Every toast stays TOAST_MS (the default). */
export const fixedToastMs = () => TOAST_MS;

/** Errors stay ERROR_TOAST_MS, toasts with an action ACTION_TOAST_MS, the rest TOAST_MS. */
export const toastMsByKind = (kind, action) =>
  kind === "error" ? ERROR_TOAST_MS : action ? ACTION_TOAST_MS : TOAST_MS;

/** A held toast that is let go again stays at least this long (time to read the rest). */
export const RESUME_MIN_MS = 2000;

/**
 * The page's toast stack for `<Toaster>`: `toast(message, kind = "info", {action})` adds one
 * (an equal message already shown is replaced, at most MAX_TOASTS kept, newest last) and
 * dismisses it after `durationMs(kind, action)`; `dismissToast(id)` removes one now.
 * `holdToast(id, held)`: its timer stops while the pointer or focus is on it (WCAG 2.2.1) and
 * runs on for what was left (at least RESUME_MIN_MS) once both have left.
 * `initialNotice` ({message, kind}): shown from the first render, dismissed after TOAST_MS.
 * Pass a stable `durationMs` (module-level) so `toast` keeps its identity.
 */
export function useToast({ initialNotice = null, durationMs = fixedToastMs } = {}) {
  const [toasts, setToasts] = useState(() =>
    initialNotice ? [{ id: 1, message: initialNotice.message, kind: initialNotice.kind }] : []
  );
  const toastIdRef = useRef(1);
  const timers = useRef(new Map()); // id -> {timer, due, left}
  const dismissToast = useCallback((id) => {
    clearTimeout(timers.current.get(id)?.timer);
    timers.current.delete(id);
    setToasts((t) => t.filter((x) => x.id !== id));
  }, []);
  const schedule = useCallback(
    (id, ms) => timers.current.set(id, { timer: setTimeout(() => dismissToast(id), ms), due: Date.now() + ms }),
    [dismissToast]
  );
  const toast = useCallback(
    (message, kind = "info", opts) => {
      const id = ++toastIdRef.current;
      const action = opts?.action;
      setToasts((t) =>
        [...t.filter((x) => x.message !== message), { id, message, kind, action }].slice(-MAX_TOASTS)
      );
      schedule(id, durationMs(kind, action));
    },
    [schedule, durationMs]
  );
  const holdToast = useCallback(
    (id, held) => {
      const t = timers.current.get(id);
      if (!t) return;
      if (held && t.left == null) {
        clearTimeout(t.timer);
        timers.current.set(id, { ...t, timer: null, left: Math.max(0, t.due - Date.now()) });
      } else if (!held && t.left != null) {
        schedule(id, Math.max(t.left, RESUME_MIN_MS));
      }
    },
    [schedule]
  );
  useEffect(() => {
    if (!initialNotice) return undefined;
    const timer = setTimeout(() => dismissToast(1), TOAST_MS);
    return () => clearTimeout(timer);
  }, [initialNotice, dismissToast]);
  return { toasts, toast, dismissToast, holdToast };
}
