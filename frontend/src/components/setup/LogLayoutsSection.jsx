import React, { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Note, Section } from "@/components/setup/parts";
import { logReviewDays, projectLogLayouts, setLogReviewDays, setProjectLogLayouts } from "@/lib/api";
import { DEFAULT_KIND } from "@/lib/itemKinds";
import {
  LOAD_FAILED,
  OFF_WARNING,
  REVIEW_DAYS_INVALID,
  REVIEW_DAYS_LABEL,
  SAVE_FAILED,
  helpText,
  parseReviewDays,
  reviewDaysHelp,
} from "@/lib/logLayouts";

const TIMEOUT_MS = 15000;
const onIds = (layouts) => layouts.filter((l) => l.enabled).map((l) => l.id);
const asText = (days) => Object.fromEntries(Object.entries(days || {}).map(([id, n]) => [id, String(n)]));

/**
 * Project setup (edit_settings): the log formats this project offers for the page's document
 * kind (GET /log-layouts, `?kind=` for kinds other than RFIs). Each one turns on its export and
 * its "add the log's columns" action; saving (PUT) changes nothing else. Turning one off warns
 * first that views keep their columns. A layout with a "Due (+N days)" column shows its
 * "Review days" (1-90, GET|PUT /log-review-days), saved with the formats. Ids are never shown.
 */
export default function LogLayoutsSection({ api, onToast, kind = DEFAULT_KIND }) {
  const withDays = kind !== DEFAULT_KIND; // only other kinds' logs have review days today
  const [state, setState] = useState({ status: "loading", layouts: [], days: {} });
  const [ticked, setTicked] = useState([]);
  const [daysText, setDaysText] = useState({});
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setState((s) => ({ ...s, status: "loading" }));
    try {
      const [out, days] = await Promise.all([
        projectLogLayouts(api, { timeoutMs: TIMEOUT_MS }, kind),
        withDays ? logReviewDays(api, kind, { timeoutMs: TIMEOUT_MS }) : null,
      ]);
      const layouts = out?.layouts || [];
      const reviewDays = days?.reviewDays || {};
      setState({ status: "ready", layouts, days: reviewDays });
      setTicked(onIds(layouts));
      setDaysText(asText(reviewDays));
    } catch (err) {
      console.error("Failed to load log formats:", err);
      setState((s) => ({ ...s, status: "error" }));
    }
  }, [api, kind, withDays]);

  useEffect(() => {
    load();
  }, [load]);

  const saved = onIds(state.layouts);
  const layoutsDirty = saved.length !== ticked.length || saved.some((id) => !ticked.includes(id));
  const changedDays = Object.fromEntries(
    Object.entries(daysText)
      .map(([id, text]) => [id, parseReviewDays(text)])
      .filter(([id, n]) => n !== null && n !== state.days[id])
  );
  const badDays = Object.values(daysText).some((text) => parseReviewDays(text) === null);
  const dirty = layoutsDirty || Object.keys(changedDays).length > 0 || badDays;
  const turningOff = state.layouts.filter((l) => l.enabled && !ticked.includes(l.id));

  const save = async () => {
    setSaving(true);
    try {
      let { layouts, days } = state;
      if (layoutsDirty) {
        // the known order, not the click order
        const ids = state.layouts.map((l) => l.id).filter((id) => ticked.includes(id));
        const out = await setProjectLogLayouts(api, ids, { timeoutMs: TIMEOUT_MS }, kind);
        layouts = out?.layouts || state.layouts;
      }
      if (Object.keys(changedDays).length) {
        const out = await setLogReviewDays(api, kind, changedDays, { timeoutMs: TIMEOUT_MS });
        days = out?.reviewDays || { ...days, ...changedDays };
      }
      setState({ status: "ready", layouts, days });
      setTicked(onIds(layouts));
      setDaysText(asText(days));
      onToast?.("Log formats saved.", "success");
    } catch (err) {
      console.error("Failed to save log formats:", err);
      onToast?.(SAVE_FAILED, "error", { action: { label: "Retry", onClick: save } });
    } finally {
      setSaving(false);
    }
  };

  const toggle = (id) => setTicked((t) => (t.includes(id) ? t.filter((x) => x !== id) : [...t, id]));
  const undo = () => {
    setTicked(saved);
    setDaysText(asText(state.days));
  };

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
              const hasDays = withDays && Object.hasOwn(daysText, l.id);
              const daysId = `${inputId}-days`;
              const daysHelpId = `${daysId}-help`;
              const parsed = hasDays ? parseReviewDays(daysText[l.id]) : null;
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
                    {hasDays ? (
                      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
                        <label htmlFor={daysId} className="text-sm text-slate-700">
                          {REVIEW_DAYS_LABEL}
                        </label>
                        <Input
                          id={daysId}
                          type="number"
                          inputMode="numeric"
                          min={1}
                          max={90}
                          step={1}
                          className="h-8 w-20 tabular-nums"
                          value={daysText[l.id]}
                          disabled={saving}
                          aria-invalid={parsed === null || undefined}
                          aria-describedby={daysHelpId}
                          onChange={(e) => setDaysText((d) => ({ ...d, [l.id]: e.target.value }))}
                        />
                        <p id={daysHelpId} className={`basis-full text-xs ${parsed === null ? "text-rose-700" : "text-slate-500"}`}>
                          {parsed === null ? REVIEW_DAYS_INVALID : reviewDaysHelp(parsed)}
                        </p>
                      </div>
                    ) : null}
                  </div>
                </li>
              );
            })}
          </ul>
          {turningOff.length ? <Note tone="warning">{OFF_WARNING}</Note> : null}
          <div className="flex items-center gap-2">
            <Button size="sm" disabled={!dirty || badDays || saving} aria-busy={saving || undefined} onClick={save}>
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
