import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Note, Section } from "@/components/setup/parts";
import { projectLogLayouts, setProjectLogLayouts } from "@/lib/api";
import { LOAD_FAILED, OFF_WARNING, SAVE_FAILED, helpText } from "@/lib/logLayouts";

const TIMEOUT_MS = 15000;
const onIds = (layouts) => layouts.filter((l) => l.enabled).map((l) => l.id);

/**
 * Project setup (edit_settings): the log formats this project offers (GET /log-layouts). Each
 * one turns on its export and its "add the log's columns" action; saving (PUT) changes nothing
 * else. Turning one off warns first that views keep their columns. Ids are never shown.
 */
export default function LogLayoutsSection({ api, onToast }) {
  const [state, setState] = useState({ status: "loading", layouts: [] });
  const [ticked, setTicked] = useState([]);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setState((s) => ({ ...s, status: "loading" }));
    try {
      const out = await projectLogLayouts(api, { timeoutMs: TIMEOUT_MS });
      const layouts = out?.layouts || [];
      setState({ status: "ready", layouts });
      setTicked(onIds(layouts));
    } catch (err) {
      console.error("Failed to load log formats:", err);
      setState((s) => ({ ...s, status: "error" }));
    }
  }, [api]);

  useEffect(() => {
    load();
  }, [load]);

  const saved = onIds(state.layouts);
  const dirty = saved.length !== ticked.length || saved.some((id) => !ticked.includes(id));
  const turningOff = state.layouts.filter((l) => l.enabled && !ticked.includes(l.id));

  const save = async () => {
    setSaving(true);
    try {
      // the known order, not the click order
      const ids = state.layouts.map((l) => l.id).filter((id) => ticked.includes(id));
      const out = await setProjectLogLayouts(api, ids, { timeoutMs: TIMEOUT_MS });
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
                  <div className="min-w-0">
                    <label htmlFor={inputId} className="text-sm font-medium text-slate-900">
                      {l.name}
                    </label>
                    {l.description ? <p className="text-sm text-slate-500">{l.description}</p> : null}
                    <p id={helpId} className="mt-0.5 text-xs text-slate-500">{helpText(l.name)}</p>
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
              <Button size="sm" variant="ghost" onClick={() => setTicked(saved)}>
                Undo changes
              </Button>
            ) : null}
          </div>
        </div>
      )}
    </Section>
  );
}
