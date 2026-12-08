import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Note, Section } from "@/components/setup/parts";
import { projectLogLayouts, setProjectLogLayouts } from "@/lib/api";
import { DEFAULT_KIND, SUBMITTAL } from "@/lib/itemKinds";
import { BUSINESS_DAYS_NOTE, LOAD_FAILED, OFF_WARNING, SAVE_FAILED, helpText } from "@/lib/logLayouts";

const TIMEOUT_MS = 15000;
const onIds = (layouts) => layouts.filter((l) => l.enabled).map((l) => l.id);

/**
 * Project setup (edit_settings): the log formats this project offers for the page's document
 * kind (GET /log-layouts, `?kind=` for kinds other than RFIs). Each one turns on its export and
 * its "add the log's columns" action; saving (PUT) changes nothing else. Turning one off warns
 * first that views keep their columns. A submittal layout's due dates come from the project's
 * NYA review time (Document types), which a line under it says. Ids are never shown.
 */
export default function LogLayoutsSection({ api, onToast, kind = DEFAULT_KIND }) {
  const [state, setState] = useState({ status: "loading", layouts: [] });
  const [ticked, setTicked] = useState([]);
  const [saving, setSaving] = useState(false);

  // the request and its reply only (state set in the continuation); load shows loading first
  const fetchLayouts = useCallback(
    () =>
      projectLogLayouts(api, { timeoutMs: TIMEOUT_MS }, kind)
        .then((out) => {
          const layouts = out?.layouts || [];
          setState({ status: "ready", layouts });
          setTicked(onIds(layouts));
        })
        .catch((err) => {
          console.error("Failed to load log formats:", err);
          setState((s) => ({ ...s, status: "error" }));
        }),
    [api, kind]
  );
  const load = useCallback(() => {
    setState((s) => ({ ...s, status: "loading" }));
    return fetchLayouts();
  }, [fetchLayouts]);

  // a new api / kind: back to loading during render, then the effect fetches
  const [loadFor, setLoadFor] = useState({ api, kind });
  if (loadFor.api !== api || loadFor.kind !== kind) {
    setLoadFor({ api, kind });
    setState((s) => ({ ...s, status: "loading" }));
  }
  useEffect(() => {
    fetchLayouts();
  }, [fetchLayouts]);

  const saved = onIds(state.layouts);
  const dirty = saved.length !== ticked.length || saved.some((id) => !ticked.includes(id));
  const turningOff = state.layouts.filter((l) => l.enabled && !ticked.includes(l.id));

  const save = async () => {
    setSaving(true);
    try {
      // the known order, not the click order
      const ids = state.layouts.map((l) => l.id).filter((id) => ticked.includes(id));
      const out = await setProjectLogLayouts(api, ids, { timeoutMs: TIMEOUT_MS }, kind);
      const layouts = out?.layouts || state.layouts;
      setState({ status: "ready", layouts });
      setTicked(onIds(layouts));
      onToast?.("Log formats saved.", "success");
    } catch (err) {
      console.error("Failed to save log formats:", err);
      onToast?.(SAVE_FAILED, "error", { action: { label: "Retry", onClick: save } });
    } finally {
      setSaving(false);
    }
  };

  const toggle = (id) => setTicked((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id]));
  const undo = () => setTicked(saved);

  return (
    <Section
      id="log-formats"
      title="Log formats"
      description="The spreadsheet logs this project keeps outside the app. A format adds its export and the action that adds its columns to a view."
    >
      {state.status === "loading" && !state.layouts.length ? (
        <p className="text-sm text-slate-500" role="status">Loading log formats…</p>
      ) : state.status === "error" ? (
        <Note tone="error">
          {LOAD_FAILED}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={load}>
            Try again
          </button>
        </Note>
      ) : !state.layouts.length ? (
        <p className="text-sm text-slate-500">No log formats are available.</p>
      ) : (
        <div className="space-y-4">
          <ul className="divide-y divide-slate-100" aria-label="Log formats">
            {state.layouts.map((l) => {
              const inputId = `log-format-${l.id}`;
              const helpId = `${inputId}-help`;
              return (
                <li key={l.id} className="flex items-start gap-3 py-3 first:pt-0 last:pb-0">
                  <input
                    id={inputId}
                    type="checkbox"
                    className="mt-0.5 h-4 w-4 shrink-0 rounded border-slate-300 accent-slate-900"
                    checked={ticked.includes(l.id)}
                    disabled={saving}
                    aria-describedby={helpId}
                    onChange={() => toggle(l.id)}
                  />
                  <div className="min-w-0 flex-1">
                    <label htmlFor={inputId} className="text-sm font-medium text-slate-900">
                      {l.name}
                    </label>
                    {l.description ? <p className="text-sm text-slate-500">{l.description}</p> : null}
                    <p id={helpId} className="mt-0.5 text-xs text-slate-500">{helpText(l.name)}</p>
                    {kind === SUBMITTAL ? <p className="mt-1 text-xs text-slate-600">{BUSINESS_DAYS_NOTE}</p> : null}
                  </div>
                </li>
              );
            })}
          </ul>
          {turningOff.length ? <Note tone="warning">{OFF_WARNING}</Note> : null}
          <div className="flex items-center gap-2">
            <Button size="sm" disabled={!dirty || saving} aria-busy={saving || undefined} onClick={save}>
              {saving ? "Saving…" : "Save log formats"}
            </Button>
            {dirty && !saving ? (
              <Button size="sm" variant="ghost" onClick={undo}>
                Undo changes
              </Button>
            ) : null}
          </div>
        </div>
      )}
    </Section>
  );
}
