import React, { useId, useState } from "react";
import { AlertCircle, Lock, Users } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { copyCheckboxState } from "@/lib/internalColumnsPanel";
import { defaultSaveAsName, saveAsNameError } from "@/lib/views";
import { cn } from "@/lib/utils";

/*
 * Save as view…: a name and who sees the view. "Everyone on the project" is offered only with
 * `canShared`; otherwise it stays visible, disabled, with `sharedReason` under it.
 *
 *   open / onOpenChange  dialog state
 *   view                 the view being copied (its name seeds the suggestion)
 *   views                every listed view (duplicate-name check, as the server's rule)
 *   canShared, sharedReason   from saveAsOptions
 *   internal, canInternal     the project's NYA columns and whether the user may edit NYA values:
 *                             "Copy this view's NYA columns (empty)" (on by default) when the
 *                             view owns some; disabled, with the reason, for a private copy
 *   onSave({name, visibility, copyInternalColumns}) -> Promise<string[] | null>  error lines, or null when saved
 */
export default function SaveViewDialog({ open, onOpenChange, view, views, canShared, sharedReason, onSave, internal = null, canInternal = false }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? (
        <SaveViewForm
          view={view}
          views={views}
          canShared={canShared}
          sharedReason={sharedReason}
          onSave={onSave}
          internal={internal}
          canInternal={canInternal}
          onCancel={() => onOpenChange(false)}
        />
      ) : null}
    </Dialog>
  );
}

const CHOICES = [
  { value: "private", label: "Only me", hint: "Listed under My views.", icon: Lock },
  { value: "shared", label: "Everyone on the project", hint: "Listed under Shared for every member.", icon: Users },
];

function SaveViewForm({ view, views, canShared, sharedReason, onSave, onCancel, internal, canInternal }) {
  const nameId = useId();
  const nameErrorId = useId();
  const reasonId = useId();
  const copyId = useId();
  const copyReasonId = useId();
  const [copyNya, setCopyNya] = useState(true);
  const [name, setName] = useState(() => defaultSaveAsName(view, views));
  const [visibility, setVisibility] = useState("private");
  const [touched, setTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [serverErrors, setServerErrors] = useState(null);

  const nameError = saveAsNameError(name, visibility, views);
  const copy = copyCheckboxState({ source: view, internal, canInternal, visibility });
  const showNameError = touched && nameError;

  const submit = async (e) => {
    e.preventDefault();
    setTouched(true);
    if (nameError || saving) return;
    setSaving(true);
    setServerErrors(null);
    const errors = await onSave({ name, visibility, copyInternalColumns: copy.shown && !copy.disabled && copyNya });
    // On success the dialog closes (and unmounts); only a refusal comes back here.
    if (errors) {
      setServerErrors(errors);
      setSaving(false);
    }
  };

  return (
    <DialogContent className="max-w-md rounded-2xl border-slate-200 p-0">
      <form onSubmit={submit} noValidate>
        <DialogHeader className="border-b border-slate-100 px-6 pb-4 pt-5">
          <DialogTitle className="text-base">Save as view</DialogTitle>
          <DialogDescription className="text-pretty text-slate-600">
            Saves the filters, saved search and columns{view?.name ? ` of ${view.name}` : ""} as a new view. Text in the
            search box is not saved.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-5 px-6 py-5">
          <div className="space-y-1.5">
            <Label htmlFor={nameId} className="text-xs font-semibold text-slate-600">
              Name
            </Label>
            <Input
              id={nameId}
              value={name}
              maxLength={200}
              autoFocus
              onFocus={(e) => e.target.select()}
              onChange={(e) => {
                setName(e.target.value);
                setServerErrors(null);
              }}
              onBlur={() => setTouched(true)}
              aria-invalid={showNameError ? true : undefined}
              aria-describedby={showNameError ? nameErrorId : undefined}
              className="bg-white"
            />
            {showNameError ? (
              <p id={nameErrorId} className="text-xs text-rose-700">
                {nameError}
              </p>
            ) : null}
          </div>

          <fieldset className="space-y-2">
            <legend className="mb-2 text-xs font-semibold text-slate-600">Who can see it</legend>
            <div role="radiogroup" className="flex flex-col gap-2">
              {CHOICES.map((c) => {
                const disabled = c.value === "shared" && !canShared;
                const checked = visibility === c.value;
                const Icon = c.icon;
                return (
                  <label
                    key={c.value}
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
                      name="visibility"
                      value={c.value}
                      checked={checked}
                      disabled={disabled}
                      aria-describedby={disabled && sharedReason ? reasonId : undefined}
                      onChange={() => {
                        setVisibility(c.value);
                        setServerErrors(null);
                      }}
                      className="mt-0.5 h-4 w-4 accent-sky-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
                    />
                    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                      <span className="flex items-center gap-1.5 font-medium">
                        <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                        {c.label}
                      </span>
                      <span className={cn("text-xs", disabled ? "text-slate-500" : "text-slate-600")}>{c.hint}</span>
                      {disabled && sharedReason ? (
                        <span id={reasonId} className="text-xs text-pretty text-slate-600">
                          {sharedReason}
                        </span>
                      ) : null}
                    </span>
                  </label>
                );
              })}
            </div>
          </fieldset>

          {copy.shown ? (
            <div className="flex items-start gap-3 text-sm">
              <input
                id={copyId}
                type="checkbox"
                checked={!copy.disabled && copyNya}
                disabled={copy.disabled}
                aria-describedby={copy.reason ? copyReasonId : undefined}
                onChange={(e) => setCopyNya(e.target.checked)}
                className="mt-0.5 h-4 w-4 accent-sky-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
              />
              <span className="flex min-w-0 flex-col gap-0.5">
                <label htmlFor={copyId} className={cn("font-medium", copy.disabled ? "text-slate-500" : "text-slate-800")}>
                  Copy this view's NYA columns (empty)
                </label>
                <span id={copy.reason ? copyReasonId : undefined} className="text-xs text-pretty text-slate-600">
                  {copy.reason ?? `New columns with the same names and options; the values stay with ${view?.name ?? "this view"}.`}
                </span>
              </span>
            </div>
          ) : null}

          {serverErrors?.length ? (
            <ul role="alert" className="flex flex-col gap-1 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-900">
              {serverErrors.map((line, i) => (
                <li key={i} className="flex items-start gap-1.5">
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span className="text-pretty">{line}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>

        <DialogFooter className="gap-2 border-t border-slate-100 px-6 py-4">
          <Button type="button" variant="outline" onClick={onCancel}>
            Cancel
          </Button>
          <Button type="submit" disabled={saving}>
            {saving ? "Saving…" : "Save view"}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  );
}
