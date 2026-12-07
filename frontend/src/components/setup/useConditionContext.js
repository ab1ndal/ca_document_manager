import { useCallback, useEffect, useRef, useState } from "react";
import { settingsErrorText } from "@/lib/conditionsSetup";
import { DEFAULT_KIND, kindParam } from "@/lib/itemKinds";

const TIMEOUT_MS = 8000;

/**
 * The project's filter mode (GET /views) and the condition schema (GET /conditions/schema),
 * fetched once for all the condition settings sections on the setup page.
 * state: loading | ready | error.
 */
export default function useConditionContext(api, kind = DEFAULT_KIND) {
  const [state, setState] = useState("loading");
  const [error, setError] = useState("");
  const [mode, setMode] = useState(null);
  const [schema, setSchema] = useState(null);
  const [tick, setTick] = useState(0);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    const opts = { timeoutMs: TIMEOUT_MS };
    Promise.all([api.get("/views", opts), api.get(`/conditions/schema?${kindParam(kind)}`, opts)]).then(
      ([views, sch]) => {
        if (!alive.current) return;
        setMode(typeof views?.mode === "string" ? views.mode : null);
        setSchema(sch);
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
  }, [api, tick, kind]);

  const reload = useCallback(() => {
    setState("loading");
    setTick((n) => n + 1);
  }, []);

  return { state, error, mode, schema, reload };
}
