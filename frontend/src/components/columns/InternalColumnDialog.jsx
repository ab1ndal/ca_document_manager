import React, { useId, useState } from "react";
import { AlertTriangle, Archive, Globe2, LayoutList, UserRound } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import OptionsEditor from "@/components/columns/OptionsEditor";
import ProblemNote from "@/components/columns/ProblemNote";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { LIMITS, TYPE_WORDS } from "@/lib/internalColumns";
import { CONTAINS_MAX, RULE_HELP, ruleBody, ruleValid, rulesFor } from "@/lib/autofill";
import {
  PERSON_COMING, PERSON_SCOPE, PROJECT_HELP, SCOPE_FIXED, TO_NOTES, TO_NOTES_HINT, TO_NOTES_RULE_HINT, accNameWarning, nameError, optionsDraft, optionsError, optionsPayload, scopeHelp,
} from "@/lib/internalColumnsPanel";
import { cn } from "@/lib/utils";

const TYPE_HINTS = {
  text: "One line, up to 500 characters",
  notes: "Several lines, up to 10,000 characters",
  date: "A calendar day",
  choice: "One of a list you set",
  yesno: "Yes, No or blank",
  number: "Any number",
  person: "People from this project's list, lead first",
  files: "Files from the RFI's ACC attachments, as download links (RFIs only)",
};

/*
 * "New NYA column" (mode "create") and "Edit <name>" (mode "edit": name, for Choice the
 * options, for Text "Change to Notes"; scope is shown, fixed). Submitting calls `onSubmit(payload)`:
 *   create -> {name, type, scope, options?}; edit -> {name?, options?, type?: "notes"} (only what changed)
 * which resolves to null (done: the dialog closes) or {text, stale} (kept open with the typed
 * values; `stale` offers "Reload view", which calls `onReload`).
 *
 *   view        {name, visibility} the column goes on
 *   initialType create only: the type picked first (default Text; the dashboard asks Person)
 *   rights      nyaRights(...) (create only: which scopes are allowed, with the reasons)
 *   fieldSource for the "also an ACC field" warning
 *   onArchive   edit only: "Archive column" (closes this dialog; the caller confirms)
 *   onConvert   edit only, Text columns: "Convert to Person column…" (closes this dialog; the
 *               caller opens the conversion; null when the user may not)
 */
export default function InternalColumnDialog({ open, onOpenChange, ...props }) {
  const returnFocus = useReturnFocus(props.focusFallbacks);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? <ColumnForm {...props} returnFocus={returnFocus} onCancel={() => onOpenChange(false)} /> : null}
    </Dialog>
  );
}

function ColumnForm({ mode = "create", column = null, initialType = "text", view, rights, fieldSource, onSubmit, onReload, onArchive, onConvert, onCancel, returnFocus }) {
  const ids = {
    name: useId(), nameMsg: useId(), type: useId(), scope: useId(), options: useId(), optMsg: useId(), fixed: useId(), notes: useId(),
  };
  const editing = mode === "edit";
  const [name, setName] = useState(editing ? column?.name ?? "" : "");
  const [type, setType] = useState(editing ? column?.type : initialType);
  const defaultScope = rights?.view?.allowed ? "view" : "project";
  const [scope, setScope] = useState(editing ? column?.scope : defaultScope);
  const [options, setOptions] = useState(() => (editing ? optionsDraft(column) : []));
  const [toNotes, setToNotes] = useState(false);
  // "Fill automatically" (project-scope RFI Text / Files columns): the column's auto-fill rule
  const rules = editing ? rulesFor(column) : [];
  const [ruleOn, setRuleOn] = useState(!!column?.autofill);
  const [contains, setContains] = useState(column?.autofill?.contains ?? "SSK");
  const rule = ruleOn && rules.length ? ruleBody(rules[0].rule, contains) : null;
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null); // {text, stale}

  const nameProblem = nameError(name);
  const optProblem = type === "choice" ? optionsError(options) : null;
  const warning = nameProblem ? null : accNameWarning(name, fieldSource);
  // a Person column is always project-wide (needs edit_settings); the view choice says why
  const shownScope = !editing && type === "person" ? "project" : scope;
  const blocked = !!nameProblem || !!optProblem || !ruleValid(rule) || (!editing && !(shownScope === "view" ? rights?.view?.allowed : rights?.project?.allowed));

  const submit = async (e) => {
    e.preventDefault();
    setTouched(true);
    if (blocked || busy) return;
    let payload;
    if (editing) {
      payload = {};
      if (name.trim() !== column.name) payload.name = name.trim();
      if (toNotes && column.type === "text") payload.type = "notes";
      if (rules.length && JSON.stringify(rule) !== JSON.stringify(column.autofill ? ruleBody(column.autofill.rule, column.autofill.contains) : null)) {
        payload.autofill = rule;
      }
      if (type === "choice") {
        const next = optionsPayload(options);
        if (JSON.stringify(next) !== JSON.stringify(column.options || [])) payload.options = next;
      }
      if (!Object.keys(payload).length) {
        onCancel();
        return;
      }
    } else {
      payload = { name: name.trim(), type, scope: shownScope, ...(type === "choice" ? { options: optionsPayload(options) } : {}) };
    }
    setBusy(true);
    setProblem(null);
    const out = await onSubmit(payload);
    if (out) {
      setProblem(out);
      setBusy(false);
    }
  };

  const reload = async () => {
    setBusy(true);
    await onReload?.();
    setProblem(null);
    setBusy(false);
  };

  const title = editing ? `Edit ${column?.name}` : "New NYA column";
  const showNameMsg = touched && nameProblem;

  return (
    <DialogContent className="max-h-[90dvh] max-w-lg gap-0 overflow-y-auto rounded-2xl border-slate-200 bg-white p-0" {...returnFocus}>
      <form onSubmit={submit} noValidate>
        <DialogHeader className="border-b border-slate-100 px-6 pb-4 pt-5 text-left">
          <DialogTitle className="text-base">{title}</DialogTitle>
          <DialogDescription className="text-pretty text-slate-600">
            {editing
              ? `Rename the column${column?.type === "choice" ? " or change its options" : column?.type === "text" ? " or change it to Notes" : ""}. Values already entered are kept.`
              : `A column your team fills in. It lives in this app only, never in ACC, and goes on ${view?.name ?? "this view"}.`}
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-5 px-6 py-5">
          <div className="space-y-1.5">
            <Label htmlFor={ids.name} className="text-xs font-semibold text-slate-600">Name</Label>
            <Input
              id={ids.name}
              value={name}
              maxLength={LIMITS.name + 20}
              autoFocus
              onChange={(e) => {
                setName(e.target.value);
                setProblem(null);
              }}
              onBlur={() => setTouched(true)}
              aria-invalid={showNameMsg ? true : undefined}
              aria-describedby={showNameMsg || warning ? ids.nameMsg : undefined}
              className="bg-white"
            />
            {showNameMsg ? (
              <p id={ids.nameMsg} className="text-xs text-rose-700">{nameProblem}</p>
            ) : warning ? (
              <p id={ids.nameMsg} className="flex items-start gap-1.5 text-xs text-amber-800">
                <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span className="text-pretty">{warning}</span>
              </p>
            ) : null}
          </div>

          {editing ? (
            <dl id={ids.fixed} className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-lg bg-slate-50 px-3.5 py-2.5 text-sm">
              <dt className="text-slate-500">Type</dt>
              <dd className="text-slate-800">{TYPE_WORDS[column?.type] ?? "Unknown"}</dd>
              <dt className="text-slate-500">Values</dt>
              <dd className="text-slate-800">{column?.scope === "project" ? "Shared by every view that shows it" : `Belong to ${view?.name ?? "this view"} only`}</dd>
              <dd className="col-span-2 pt-1 text-xs text-slate-500">{SCOPE_FIXED}</dd>
            </dl>
          ) : null}
          {editing && column?.type === "text" ? (
            <label className={cn("flex items-start gap-2.5 rounded-lg border border-slate-200 px-3.5 py-2.5 text-sm", rule ? "cursor-not-allowed" : "cursor-pointer")}>
              <input
                type="checkbox"
                checked={toNotes}
                disabled={!!rule}
                onChange={(e) => {
                  setToNotes(e.target.checked);
                  setProblem(null);
                }}
                aria-describedby={ids.notes}
                className="mt-0.5 h-4 w-4 accent-sky-700"
              />
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className="font-medium text-slate-800">{TO_NOTES}</span>
                <span id={ids.notes} className="text-xs text-pretty text-slate-600">{rule ? TO_NOTES_RULE_HINT : TO_NOTES_HINT}</span>
              </span>
            </label>
          ) : null}
          {rules.length ? (
            <fieldset className="space-y-2 rounded-lg border border-slate-200 px-3.5 py-2.5 text-sm">
              <legend className="px-1 text-xs font-semibold text-slate-600">Fill automatically</legend>
              <label className="flex cursor-pointer items-start gap-2.5">
                <input
                  type="checkbox"
                  checked={ruleOn}
                  disabled={toNotes}
                  onChange={(e) => {
                    setRuleOn(e.target.checked);
                    setProblem(null);
                  }}
                  className="mt-0.5 h-4 w-4 accent-sky-700"
                />
                <span className="font-medium text-slate-800">{rules[0].words}</span>
              </label>
              {ruleOn && rules[0].rule === "attachments" ? (
                <Input
                  aria-label="Name contains"
                  value={contains}
                  maxLength={CONTAINS_MAX}
                  onChange={(e) => setContains(e.target.value)}
                  aria-invalid={!ruleValid(rule)}
                />
              ) : null}
              <p className="text-xs text-pretty text-slate-600">{RULE_HELP}</p>
            </fieldset>
          ) : null}
          {editing ? null : (
            <>
              <fieldset className="space-y-2">
                <legend className="mb-2 text-xs font-semibold text-slate-600">Type</legend>
                <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
                  {Object.entries(TYPE_WORDS).map(([value, label]) => {
                    const checked = type === value;
                    return (
                      <label
                        key={value}
                        className={cn(
                          "flex cursor-pointer items-start gap-2 rounded-lg border px-2.5 py-2 text-sm transition-colors",
                          checked ? "border-sky-600 bg-sky-50/70 text-slate-900" : "border-slate-200 bg-white text-slate-800 hover:border-slate-300"
                        )}
                      >
                        <input
                          type="radio"
                          name={ids.type}
                          value={value}
                          checked={checked}
                          onChange={() => {
                            setType(value);
                            setProblem(null);
                          }}
                          className="mt-0.5 h-4 w-4 accent-sky-700"
                        />
                        <span className="flex min-w-0 flex-col">
                          <span className="font-medium">{label}</span>
                          <span className="text-xs text-slate-500">{TYPE_HINTS[value]}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>
                {type === "text" ? <p className="text-xs text-pretty text-slate-600">{PERSON_COMING}</p> : null}
              </fieldset>

              <fieldset className="space-y-2">
                <legend className="mb-2 text-xs font-semibold text-slate-600">Where the values belong</legend>
                <div className="flex flex-col gap-2">
                  <ScopeChoice
                    value="view"
                    label="This view"
                    hint={scopeHelp(view?.name ?? "this view")}
                    icon={LayoutList}
                    checked={shownScope === "view"}
                    state={type === "person" ? { allowed: false, reason: PERSON_SCOPE } : rights?.view}
                    onPick={() => setScope("view")}
                    group={ids.scope}
                  />
                  <ScopeChoice
                    value="project"
                    label="Whole project"
                    hint={PROJECT_HELP}
                    icon={Globe2}
                    checked={shownScope === "project"}
                    state={rights?.project}
                    onPick={() => setScope("project")}
                    group={ids.scope}
                  />
                </div>
                <p className="text-xs text-slate-600">{SCOPE_FIXED}</p>
              </fieldset>
            </>
          )}

          {type === "choice" ? (
            <fieldset className="space-y-2">
              <legend className="mb-2 text-xs font-semibold text-slate-600">Options</legend>
              <OptionsEditor
                rows={options}
                onChange={(rows) => {
                  setOptions(rows);
                  setProblem(null);
                }}
                idPrefix={ids.options}
                describedBy={touched && optProblem ? ids.optMsg : undefined}
              />
              {touched && optProblem ? <p id={ids.optMsg} className="text-xs text-rose-700">{optProblem}</p> : null}
              {editing ? <p className="text-xs text-pretty text-slate-500">Retired options stay on the cells that have them, marked “(retired)”, and can't be picked for new values.</p> : null}
            </fieldset>
          ) : null}

          <ProblemNote problem={problem} onReload={onReload ? reload : null} busy={busy} />
        </div>

        <DialogFooter className="gap-2 border-t border-slate-100 px-6 py-4 sm:justify-between">
          {editing && (onArchive || (onConvert && column?.type === "text")) ? (
            <div className="flex flex-wrap gap-1">
              {onArchive ? (
                <Button type="button" variant="ghost" className="text-rose-700 hover:bg-rose-50 hover:text-rose-800" onClick={onArchive} disabled={busy}>
                  <Archive aria-hidden="true" />
                  Archive column
                </Button>
              ) : null}
              {onConvert && column?.type === "text" ? (
                <Button type="button" variant="ghost" onClick={onConvert} disabled={busy}>
                  <UserRound aria-hidden="true" />
                  Convert to Person column…
                </Button>
              ) : null}
            </div>
          ) : (
            <span />
          )}
          <div className="flex gap-2">
            <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy || (touched && blocked)} aria-busy={busy || undefined}>
              {busy ? "Saving…" : editing ? "Save changes" : "Add column"}
            </Button>
          </div>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}

function ScopeChoice({ value, label, hint, icon, checked, state, onPick, group }) {
  const Icon = icon;
  const reasonId = useId();
  const disabled = !state?.allowed;
  return (
    <label
      className={cn(
        "flex items-start gap-3 rounded-xl border px-3.5 py-3 text-sm transition-colors",
        disabled
          ? "cursor-not-allowed border-slate-200 bg-slate-50 text-slate-500"
          : checked
            ? "cursor-pointer border-sky-600 bg-sky-50/70 text-slate-900"
            : "cursor-pointer border-slate-200 bg-white text-slate-800 hover:border-slate-300"
      )}
    >
      <input
        type="radio"
        name={group}
        value={value}
        checked={checked && !disabled}
        disabled={disabled}
        aria-describedby={disabled && state?.reason ? reasonId : undefined}
        onChange={onPick}
        className="mt-0.5 h-4 w-4 accent-sky-700"
      />
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="flex items-center gap-1.5 font-medium">
          <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          {label}
        </span>
        <span className={cn("text-xs text-pretty", disabled ? "text-slate-500" : "text-slate-600")}>{hint}</span>
        {disabled && state?.reason ? (
          <span id={reasonId} className="text-xs text-pretty text-slate-600">{state.reason}</span>
        ) : null}
      </span>
    </label>
  );
}
