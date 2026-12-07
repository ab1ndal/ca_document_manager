import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { updatePerson } from "@/lib/api";
import {
  describePeopleError,
  normalizeInitials,
  personName,
  validateCompanyInitials,
  validateEmail,
  validateInitials,
} from "@/lib/setup";

const TIMEOUT_MS = 8000;

function Shell({ open, onOpenChange, busy, title, description, children, onSubmit, submitLabel, extra }) {
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="max-w-md gap-5 rounded-2xl border-slate-200 bg-white">
        <DialogHeader className="text-left">
          <DialogTitle className="text-base">{title}</DialogTitle>
          <DialogDescription className="text-sm text-pretty text-slate-600">{description}</DialogDescription>
        </DialogHeader>
        <form onSubmit={onSubmit} noValidate className="flex flex-col gap-4">
          {children}
          <DialogFooter className="gap-2 sm:gap-0">
            {extra}
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy} aria-busy={busy || undefined}>
              {busy ? "Saving…" : submitLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ErrorLine({ id, text }) {
  return text ? (
    <p id={id} role="alert" className="text-xs text-rose-700">
      {text}
    </p>
  ) : null;
}

/**
 * "Project-only initials…" of an NYA staff person (PM; rare): initials used on this project only.
 * Their NYA-wide initials are changed on the NYA list by an Admin. "Use NYA-wide initials" clears
 * the override. `onSaved(person)`.
 */
export function ProjectInitialsDialog({ api, person, open, onOpenChange, onSaved }) {
  const id = useId();
  const [value, setValue] = useState(person?.initialsOverride ? person.initials : "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const name = personName(person);

  const save = async (initials) => {
    setBusy(true);
    setError("");
    try {
      const saved = await updatePerson(api, person.id, { version: person.version, initials }, { timeoutMs: TIMEOUT_MS });
      onSaved(saved);
      onOpenChange(false);
    } catch (err) {
      setError(describePeopleError(err, "Couldn't save those initials."));
    } finally {
      setBusy(false);
    }
  };
  const submit = (e) => {
    e.preventDefault();
    const problem = validateInitials(value);
    if (problem) {
      setError(problem);
      return;
    }
    save(normalizeInitials(value));
  };

  return (
    <Shell
      open={open}
      onOpenChange={onOpenChange}
      busy={busy}
      title={`Project-only initials for ${name}`}
      description={`Used on this project only, for example when ${name}'s NYA initials belong to someone else here. NYA-wide initials are changed on the NYA list by an Admin.`}
      onSubmit={submit}
      submitLabel="Save initials"
      extra={
        person?.initialsOverride ? (
          <Button type="button" variant="ghost" className="sm:mr-auto" onClick={() => save("")} disabled={busy}>
            Use NYA-wide initials
          </Button>
        ) : null
      }
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>Initials</Label>
        <Input
          id={id}
          autoFocus
          maxLength={4}
          autoComplete="off"
          spellCheck={false}
          value={value}
          onChange={(e) => {
            setValue(e.target.value.toUpperCase());
            setError("");
          }}
          aria-invalid={!!error || undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          className="w-28 bg-white font-medium uppercase tracking-wide"
        />
        <ErrorLine id={`${id}-error`} text={error} />
      </div>
    </Shell>
  );
}

/** "Edit…" of an outside person (name, company, email, initials) or a company (name, initials). */
export function EditPersonDialog({ api, person, open, onOpenChange, onSaved }) {
  const company = person?.kind === "company";
  const ids = { name: useId(), company: useId(), email: useId(), initials: useId() };
  const [form, setForm] = useState({
    name: person?.name ?? "",
    company: person?.company ?? "",
    email: person?.email ?? "",
    initials: person?.initials ?? "",
  });
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => {
    setForm((f) => ({ ...f, [k]: k === "initials" ? e.target.value.toUpperCase() : e.target.value }));
    setErrors((x) => ({ ...x, [k]: undefined, form: undefined }));
  };

  const submit = async (e) => {
    e.preventDefault();
    const next = {};
    if (!form.name.trim()) next.name = "Enter a name.";
    if (!company && form.email.trim() && validateEmail(form.email)) next.email = validateEmail(form.email);
    const initialsProblem = company ? validateCompanyInitials(form.initials) : validateInitials(form.initials);
    if (initialsProblem) next.initials = initialsProblem;
    setErrors(next);
    if (Object.keys(next).length) return;
    const body = { version: person.version };
    if (form.name.trim() !== (person.name ?? "")) body.name = form.name.trim();
    if (!company && form.company.trim() !== (person.company ?? "")) body.company = form.company.trim();
    if (!company && form.email.trim() !== (person.email ?? "")) body.email = form.email.trim();
    if (normalizeInitials(form.initials) !== (person.initials ?? "")) body.initials = normalizeInitials(form.initials);
    if (Object.keys(body).length === 1) {
      onOpenChange(false);
      return;
    }
    setBusy(true);
    try {
      const saved = await updatePerson(api, person.id, body, { timeoutMs: TIMEOUT_MS });
      onSaved(saved);
      onOpenChange(false);
    } catch (err) {
      if (err?.body?.error === "initials_taken") setErrors({ initials: describePeopleError(err) });
      else setErrors({ form: describePeopleError(err) });
    } finally {
      setBusy(false);
    }
  };

  const input = (k, extra = {}) => (
    <Input
      id={ids[k]}
      autoComplete="off"
      value={form[k]}
      onChange={set(k)}
      aria-invalid={!!errors[k] || undefined}
      aria-describedby={errors[k] ? `${ids[k]}-error` : undefined}
      className="bg-white"
      {...extra}
    />
  );
  return (
    <Shell
      open={open}
      onOpenChange={onOpenChange}
      busy={busy}
      title={`Edit ${personName(person)}`}
      description="Changes show everywhere this person is assigned. Their earlier initials stay reserved for them."
      onSubmit={submit}
      submitLabel="Save"
    >
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={ids.name}>Name</Label>
        {input("name", { autoFocus: true, maxLength: 200 })}
        <ErrorLine id={`${ids.name}-error`} text={errors.name} />
      </div>
      {!company ? (
        <>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={ids.company}>
              Company <span className="font-normal text-slate-500">(optional)</span>
            </Label>
            {input("company", { maxLength: 120 })}
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={ids.email}>
              Email <span className="font-normal text-slate-500">(optional)</span>
            </Label>
            {input("email", { type: "email", spellCheck: false })}
            <ErrorLine id={`${ids.email}-error`} text={errors.email} />
          </div>
        </>
      ) : null}
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={ids.initials}>Initials</Label>
        {input("initials", { maxLength: company ? 8 : 4, spellCheck: false, className: "w-32 bg-white font-medium uppercase tracking-wide" })}
        <ErrorLine id={`${ids.initials}-error`} text={errors.initials} />
      </div>
      <ErrorLine text={errors.form} />
    </Shell>
  );
}
