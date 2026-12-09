import { useCallback, useEffect, useRef, useState } from "react";
import { settingsErrorText, staleOutcome } from "@/lib/conditionsSetup";
import { MOVES_NOT_SAVED, movesPending } from "@/lib/tagMoves";

const TIMEOUT_MS = 8000;
// a save waits up to 20 s for a running sync, then applies the rules in the request
const SAVE_TIMEOUT_MS = 60000;

/**
 * Loads one project settings document (GET /settings/<kind>) and saves it (PUT with the version
 * it was read at). state: loading | ready | error. save(value) resolves to null when saved, else
 * {message, stale}; on a stale answer the server's version and value are adopted (the caller
 * drops its draft), so a later save can never silently replace someone else's change.
 */
export default function useSettingsDoc(api, kind) {
  const [state, setState] = useState("loading");
  const [error, setError] = useState("");
  const [doc, setDoc] = useState(null);
  const alive = useRef(true);

  const [tick, setTick] = useState(0);

  useEffect(() => {
    alive.current = true;
    const opts = { timeoutMs: TIMEOUT_MS };
    api.get(`/settings/${kind}`, opts).then(
      (settings) => {
        if (!alive.current) return;
        setDoc({ version: settings?.version, value: settings?.value ?? null });
        setState("ready");
      },
      (err) => {
        if (!alive.current) return;
        setError(settingsErrorText(err));
        setState("error");
      }
    );
    return () => {
      alive.current = false;
    };
  }, [api, kind, tick]);

  const reload = useCallback(() => {
    setState("loading");
    setTick((n) => n + 1);
  }, []);

  const save = useCallback(
    // `confirm` resends a save the server asked to confirm; `onSaved(answer)` sees the reply
    // (e.g. the tags save's `moved` counts). A 409 `moves_pending` resolves to {pending: body}.
    async (value, { confirm = false, onSaved } = {}) => {
      try {
        const body = { version: doc?.version, value, ...(confirm ? { confirm: true } : {}) };
        const next = await api.put(`/settings/${kind}`, body, { timeoutMs: SAVE_TIMEOUT_MS });
        if (alive.current) setDoc({ version: next?.version ?? doc?.version, value: next?.value ?? value });
        onSaved?.(next);
        return null;
      } catch (err) {
        const pending = movesPending(err);
        if (pending) return { message: MOVES_NOT_SAVED, stale: false, pending };
        const stale = staleOutcome(err);
        if (stale) {
          if (alive.current && stale.version !== undefined) setDoc({ version: stale.version, value: stale.value });
          return { message: stale.message, stale: true };
        }
        return { message: settingsErrorText(err), stale: false };
      }
    },
    [api, kind, doc]
  );

  return { state, error, doc, save, reload };
}
