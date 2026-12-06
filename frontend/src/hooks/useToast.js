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

/**
 * The page's toast stack for `<Toaster>`: `toast(message, kind = "info", {action})` adds one
 * (an equal message already shown is replaced, at most MAX_TOASTS kept, newest last) and
 * dismisses it after `durationMs(kind, action)`; `dismissToast(id)` removes one now.
 * `initialNotice` ({message, kind}): shown from the first render, dismissed after TOAST_MS.
 * Pass a stable `durationMs` (module-level) so `toast` keeps its identity.
 */
export function useToast({ initialNotice = null, durationMs = fixedToastMs } = {}) {
  const [toasts, setToasts] = useState(() =>
    initialNotice ? [{ id: 1, message: initialNotice.message, kind: initialNotice.kind }] : []
  );
  const toastIdRef = useRef(1);
  const dismissToast = useCallback((id) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const toast = useCallback(
    (message, kind = "info", opts) => {
      const id = ++toastIdRef.current;
      const action = opts?.action;
      setToasts((t) =>
        [...t.filter((x) => x.message !== message), { id, message, kind, action }].slice(-MAX_TOASTS)
      );
      setTimeout(() => dismissToast(id), durationMs(kind, action));
    },
    [dismissToast, durationMs]
  );
  useEffect(() => {
    if (!initialNotice) return undefined;
    const timer = setTimeout(() => dismissToast(1), TOAST_MS);
    return () => clearTimeout(timer);
  }, [initialNotice, dismissToast]);
  return { toasts, toast, dismissToast };
}
