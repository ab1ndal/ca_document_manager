import { useCallback, useEffect, useRef, useState } from "react";
import { settingsErrorText } from "@/lib/conditionsSetup";

const TIMEOUT_MS = 8000;

/**
 * Loads one project settings document (GET /settings/<kind>) with the project's mode
 * (GET /views) and the condition schema, and saves it (PUT with the version it was read at).
 * state: loading | ready | error. save(value) resolves to null when saved, else the message.
 */
export default function useSettingsDoc(api, kind) {
  const [state, setState] = useState("loading");
  const [error, setError] = useState("");
  const [mode, setMode] = useState(null);
  const [schema, setSchema] = useState(null);
  const [doc, setDoc] = useState(null);
  const alive = useRef(true);

  const [tick, setTick] = useState(0);

  useEffect(() => {
    alive.current = true;
    const opts = { timeoutMs: TIMEOUT_MS };
    Promise.all([
      api.get("/views", opts),
      api.get("/conditions/schema?kind=rfi", opts),
      api.get(`/settings/${kind}`, opts),
    ]).then(
      ([views, sch, settings]) => {
        if (!alive.current) return;
        setMode(typeof views?.mode === "string" ? views.mode : null);
        setSchema(sch);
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
    async (value) => {
      try {
        const next = await api.put(`/settings/${kind}`, { version: doc?.version, value }, { timeoutMs: TIMEOUT_MS });
        if (alive.current) setDoc({ version: next?.version ?? doc?.version, value: next?.value ?? value });
        return null;
      } catch (err) {
        return settingsErrorText(err);
      }
    },
    [api, kind, doc]
  );

  return { state, error, mode, schema, doc, save, reload };
}
