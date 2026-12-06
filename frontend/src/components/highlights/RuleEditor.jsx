import React, { useId, useMemo, useState } from "react";
import { Check, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import ConditionEditor from "@/components/conditions/ConditionEditor";
import TryItPanel from "@/components/conditions/TryItPanel";
import { Note } from "@/components/setup/parts";
import { RuleChip } from "@/components/highlights/RuleList";
import { clientErrors } from "@/lib/conditions";
import { paletteEntry } from "@/lib/highlightPalette";
import { validateDraft } from "@/lib/highlightRules";
import { cn } from "@/lib/utils";
import { useItemKind } from "@/hooks/useItemKind";

/*
 * One rule's editor (the page's side panel): Name, Color, the shared ConditionEditor and
 * Try it. Save stays disabled while the draft or its conditions have something to fix.
 *
 *   draft       {id, version, name, color, condition, enabled} (id null = a new rule)
 *   title       panel heading ("New highlight rule", "Edit …")
 *   palette     the payload's [{id, name}]      rules  the project's rules (duplicate names)
 *   schema      GET /conditions/schema (null while loading)   schemaError  words, or ""
 *   api / tryViewId / tryViewName  Try it over the view open on the RFI page (or the scope)
 *   note        {tone, text, action?: {label, run}} - a conflict / removed message
 *   error       words for the last failed save (422 messages, permission, network)
 *   saving, onChange(draft), onSave(), onCancel(), nameRef
 */
export default function RuleEditor({
  draft,
  title,
  palette,
  rules,
  schema,
  schemaError,
  onRetrySchema,
  api,
  tryViewId,
  tryViewName,
  note,
  error,
  saving,
  onChange,
  onSave,
  onCancel,
  nameRef,
}) {
  const ui = useItemKind();
  const headingId = useId();
  const nameId = useId();
  const colorLabelId = useId();
  const [touched, setTouched] = useState(false);

  const draftErrors = useMemo(() => validateDraft(draft, rules, palette), [draft, rules, palette]);
  const condErrors = useMemo(
    () => (schema ? clientErrors(draft.condition, schema, { requireLeaf: true }) : ["schema"]),
    [draft.condition, schema]
  );
  const nameError = touched || draft.name ? draftErrors.name : undefined;
  const canSave = !saving && !draftErrors.name && !draftErrors.color && condErrors.length === 0;
  const tryBody =
    schema && condErrors.length === 0
      ? { kind: ui.kind, target: "highlight", condition: draft.condition, ...(tryViewId ? { viewId: tryViewId } : {}) }
      : null;
  const shownName = draft.name.trim() || "New rule";
  const problem = draftErrors.name
    ? draftErrors.name
    : condErrors.length && schema
      ? "Finish the conditions to save."
      : "";

  const set = (patch) => onChange({ ...draft, ...patch });

  return (
    <section
      aria-labelledby={headingId}
      className="flex flex-col gap-5 rounded-2xl border border-slate-200 bg-white px-5 py-5 shadow-sm"
      onKeyDown={(e) => {
        // Escape closes the panel (the page asks first when there are unsaved changes). Keys
        // from portaled menus/listboxes (a select's or value picker's own Escape) bubble here
        // through React but sit outside this section in the DOM: those are not ours.
        if (e.key !== "Escape" || saving || e.defaultPrevented || !e.currentTarget.contains(e.target)) return;
        e.preventDefault();
        onCancel();
      }}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 id={headingId} className="text-base font-semibold tracking-tight text-balance text-slate-900">
            {title}
          </h3>
          <p className="mt-1 text-sm text-slate-500">{ui.nounPlural} that match get this highlight in the table and the export.</p>
        </div>
        <Button type="button" variant="ghost" size="icon" className="h-8 w-8 shrink-0" aria-label="Close the editor" onClick={onCancel} disabled={saving}>
          <X aria-hidden="true" />
        </Button>
      </div>

      {note ? (
        <Note tone={note.tone}>
          <span>{note.text}</span>
          {note.action ? (
            <>
              {" "}
              <button type="button" className="font-medium underline underline-offset-2" onClick={note.action.run}>
                {note.action.label}
              </button>
            </>
          ) : null}
        </Note>
      ) : null}

      <div className="flex flex-col gap-1.5">
        <Label htmlFor={nameId}>Name</Label>
        <Input
          id={nameId}
          ref={nameRef}
          value={draft.name}
          maxLength={80}
          autoComplete="off"
          placeholder="e.g. Impacting field work"
          onChange={(e) => set({ name: e.target.value })}
          onBlur={() => setTouched(true)}
          aria-invalid={!!nameError || undefined}
          aria-describedby={nameError ? `${nameId}-error` : undefined}
          className="bg-white"
        />
        {nameError ? (
          <p id={`${nameId}-error`} className="text-sm text-rose-700">
            {nameError}
          </p>
        ) : null}
      </div>

      <fieldset className="flex flex-col gap-2">
        <legend id={colorLabelId} className="mb-2 text-sm font-medium leading-none">
          Color
        </legend>
        <div role="radiogroup" aria-labelledby={colorLabelId} className="flex flex-wrap items-center gap-2">
          {palette.map((p) => {
            const c = paletteEntry(p.id);
            const on = draft.color === p.id;
            return (
              <label key={p.id} className="relative cursor-pointer" title={p.name}>
                <input
                  type="radio"
                  name={`${nameId}-color`}
                  value={p.id}
                  checked={on}
                  onChange={() => set({ color: p.id })}
                  aria-label={p.name}
                  className="peer sr-only"
                />
                <span
                  aria-hidden="true"
                  style={{ background: c.chip.bg, borderColor: on ? c.chip.text : c.chip.border }}
                  className={cn(
                    "flex h-8 w-8 items-center justify-center rounded-full border-2 transition-shadow duration-150",
                    "peer-focus-visible:ring-2 peer-focus-visible:ring-sky-600 peer-focus-visible:ring-offset-2",
                    on && "shadow-[0_1px_3px_rgb(15_23_42/0.25)]"
                  )}
                >
                  <span className="flex h-4 w-4 items-center justify-center rounded-full" style={{ background: c.marker }}>
                    {on ? <Check className="h-3 w-3 text-white" strokeWidth={3} /> : null}
                  </span>
                </span>
              </label>
            );
          })}
        </div>
        <p className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
          <span>{palette.find((p) => p.id === draft.color)?.name ?? "No color"} · in the table:</span>
          <RuleChip name={shownName} color={draft.color} />
        </p>
        {draftErrors.color && touched ? <p className="text-sm text-rose-700">{draftErrors.color}</p> : null}
      </fieldset>

      <div className="flex flex-col gap-2">
        <h4 className="text-sm font-medium leading-none">Highlight {ui.countMany} where</h4>
        {schema ? (
          <ConditionEditor
            value={draft.condition}
            schema={schema}
            onChange={(condition) => set({ condition })}
            requireLeaf
            label={`Conditions for ${shownName}`}
            emptyText="No conditions yet — add at least one."
          />
        ) : schemaError ? (
          <Note tone="error">
            {schemaError}{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={onRetrySchema}>
              Try again
            </button>
          </Note>
        ) : (
          <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading the condition editor">
            {[0, 1].map((i) => (
              <div key={i} className="h-8 w-full animate-pulse rounded-md bg-slate-100 motion-reduce:animate-none" />
            ))}
          </div>
        )}
      </div>

      <TryItPanel
        api={api}
        target="highlight"
        body={tryBody}
        title={tryViewName ? `Try it on "${tryViewName}"` : `Try it on all ${ui.countMany} in scope`}
        idleText={`Add a condition to see which ${ui.countMany} this rule highlights.`}
      />

      {error ? <Note tone="error">{error}</Note> : null}

      <div className="flex flex-wrap items-center justify-end gap-3 border-t border-slate-100 pt-4">
        {!canSave && !saving && problem && (touched || draft.name || draft.condition) ? <p className="mr-auto text-sm text-slate-600">{problem}</p> : null}
        <Button type="button" variant="outline" onClick={onCancel} disabled={saving}>
          Cancel
        </Button>
        <Button
          type="button"
          onClick={() => {
            setTouched(true);
            if (canSave) onSave();
          }}
          disabled={!canSave}
          aria-busy={saving || undefined}
        >
          {saving ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
          {draft.id ? "Save" : "Save rule"}
        </Button>
      </div>
    </section>
  );
}
