import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import StaffPicker from "@/components/setup/StaffPicker";
import { addPerson } from "@/lib/api";
import { proposeInitials } from "@/lib/people";
import {
  ADD_PEOPLE_KINDS,
  NEW_GROUP_NOTE,
  NOT_IN_LIST,
  PROJECT_ROLES,
  describePeopleError,
  normalizeInitials,
  roleLabel,
  validateCompanyInitials,
  validateEmail,
  validateInitials,
} from "@/lib/setup";

const TIMEOUT_MS = 8000;

const firstName = (name) => String(name ?? "").trim().split(/\s+/)[0] || "them";

function Field({ id, label, optional, children, help, error }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>
        {label} {optional ? <span className="font-normal text-slate-500">(optional)</span> : null}
      </Label>
      {children}
      {error ? (
        <p id={`${id}-error`} role="alert" className="text-xs text-rose-700">
          {error}
        </p>
      ) : help ? (
        <p id={`${id}-help`} className="text-xs text-slate-500">
          {help}
        </p>
      ) : null}
    </div>
  );
}

/** NYA staff: pick from the NYA list, a role, and (only when the server asks) project-only initials. */
function StaffForm({ api, onAdded, onCancel, onOpenFirmList }) {
  const roleId = useId();
  const initialsId = useId();
  const [picked, setPicked] = useState(null);
  const [role, setRole] = useState("staff");
  const [clash, setClash] = useState(null); // {holder} once the server answered initials_taken
  const [initials, setInitials] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const reactivate = picked?.onProject === "inactive";

  const submit = async (e) => {
    e.preventDefault();
    if (!picked) {
      setError("Pick someone from the NYA list.");
      return;
    }
    const body = { kind: "staff", firmPersonId: picked.firmPersonId, role, reactivate };
    if (clash) {
      const problem = validateInitials(initials);
      if (problem) {
        setError(problem);
        return;
      }
      body.initials = normalizeInitials(initials);
    }
    setBusy(true);
    setError("");
    try {
      const person = await addPerson(api, body, { timeoutMs: TIMEOUT_MS });
      onAdded(person, reactivate ? "reactivated" : "added");
    } catch (err) {
      if (err?.body?.error === "initials_taken") {
        setClash({ holder: err.body.holder || "someone else" });
        setError(clash ? describePeopleError(err) : "");
      } else {
        setError(describePeopleError(err, "Couldn't add them — please try again."));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <StaffPicker
        api={api}
        selected={picked}
        autoFocus
        onPick={(c) => {
          setPicked(c);
          setClash(null);
          setInitials("");
          setError("");
        }}
        notFound={
          onOpenFirmList ? (
            <button type="button" className="self-start text-xs font-medium text-sky-800 underline underline-offset-2" onClick={onOpenFirmList}>
              Add someone to the NYA list
            </button>
          ) : null
        }
      />
      {picked ? (
        <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-slate-50/60 px-3.5 py-3">
          <div className="flex items-start gap-3">
            <span className="inline-flex h-7 min-w-[2.25rem] items-center justify-center rounded-md bg-white px-1.5 text-xs font-semibold tracking-wide text-slate-700 ring-1 ring-slate-200 tabular-nums">
              {picked.initials || "—"}
            </span>
            <div className="min-w-0 text-sm">
              <p className="font-medium text-slate-900">{picked.name || "Name not set"}</p>
              <p className="text-slate-600">
                {picked.initials ? `Initials ${picked.initials} (NYA-wide)` : "Initials are set when they're added"}
                {picked.jobTitle ? ` · ${picked.jobTitle}` : ""}
              </p>
              {picked.unreviewed ? <p className="mt-1 text-slate-600">{NEW_GROUP_NOTE} Adding them confirms they work on this project; they stay in the Admin's review.</p> : null}
              {reactivate ? <p className="mt-1 text-slate-600">They're inactive on this project. Adding them makes them active again.</p> : null}
            </div>
          </div>
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={roleId}>Role</Label>
              <Select value={role} onValueChange={setRole} disabled={busy}>
                <SelectTrigger id={roleId} className="h-8 w-28 bg-white">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {PROJECT_ROLES.map((r) => (
                    <SelectItem key={r.value} value={r.value}>
                      {r.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {clash ? (
              <div className="flex min-w-[14rem] flex-1 flex-col gap-1.5">
                <Label htmlFor={initialsId}>Project-only initials</Label>
                <Input
                  id={initialsId}
                  value={initials}
                  maxLength={4}
                  autoComplete="off"
                  spellCheck={false}
                  onChange={(e) => {
                    setInitials(e.target.value.toUpperCase());
                    setError("");
                  }}
                  aria-describedby={`${initialsId}-why`}
                  className="h-8 w-24 bg-white font-medium uppercase tracking-wide"
                />
              </div>
            ) : null}
          </div>
          {clash ? (
            <p id={`${initialsId}-why`} className="text-sm text-amber-900">
              {picked.initials || "Their initials"} {picked.initials ? "is" : "are"} used on this project by {clash.holder}. Give{" "}
              {firstName(picked.name)} project-only initials (1 to 4 letters):
            </p>
          ) : null}
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="text-sm text-rose-700">
          {error}
        </p>
      ) : null}
      <p className="text-xs text-slate-500">{NOT_IN_LIST}</p>
      <DialogFooter className="gap-2 sm:gap-0">
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !picked} aria-busy={busy || undefined}>
          {busy ? "Adding…" : reactivate ? "Make active again" : `Add as ${roleLabel(role)}`}
        </Button>
      </DialogFooter>
    </form>
  );
}

/** An outside person or a company: name (label), company / email (person), initials pre-filled. */
function OutsideForm({ api, kind, taken, onAdded, onCancel }) {
  const company = kind === "company";
  const nameId = useId();
  const companyId = useId();
  const emailId = useId();
  const initialsId = useId();
  const [name, setName] = useState("");
  const [org, setOrg] = useState("");
  const [email, setEmail] = useState("");
  const [initials, setInitials] = useState("");
  const [typed, setTyped] = useState(false); // the initials were typed, not proposed
  const [errors, setErrors] = useState({});
  const [duplicate, setDuplicate] = useState(null); // the label the server says is already listed
  const [busy, setBusy] = useState(false);
  const shownInitials = typed ? initials : proposeInitials(kind, name, taken);

  const submit = async (e, confirmDuplicate = false) => {
    e?.preventDefault();
    const next = {};
    if (!name.trim()) next.name = company ? "Enter the company or group's name." : "Enter their name.";
    if (!company && email.trim() && validateEmail(email)) next.email = validateEmail(email);
    if (shownInitials) {
      const problem = company ? validateCompanyInitials(shownInitials) : validateInitials(shownInitials);
      if (problem) next.initials = problem;
    }
    setErrors(next);
    if (Object.keys(next).length) return;
    const body = { kind, name: name.trim() };
    if (!company && org.trim()) body.company = org.trim();
    if (!company && email.trim()) body.email = email.trim();
    if (shownInitials) body.initials = normalizeInitials(shownInitials);
    if (confirmDuplicate) body.confirmDuplicate = true;
    setBusy(true);
    try {
      const person = await addPerson(api, body, { timeoutMs: TIMEOUT_MS });
      onAdded(person, "added");
    } catch (err) {
      const code = err?.body?.error;
      if (code === "initials_taken") setErrors({ initials: describePeopleError(err) });
      else if (code === "person_exists") setDuplicate(err.body?.person?.label || name.trim());
      else setErrors({ form: describePeopleError(err, "Couldn't add them — please try again.") });
    } finally {
      setBusy(false);
    }
  };

  const describedBy = (id, key) => (errors[key] ? `${id}-error` : `${id}-help`);
  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Field id={nameId} label="Name" error={errors.name} help={company ? "As the log writes it, e.g. SCHUFF or Hennebery Eddy." : null}>
        <Input
          id={nameId}
          autoFocus
          autoComplete="off"
          maxLength={200}
          value={name}
          onChange={(e) => {
            setName(e.target.value);
            setDuplicate(null);
            setErrors((x) => ({ ...x, name: undefined }));
          }}
          aria-invalid={!!errors.name || undefined}
          aria-describedby={describedBy(nameId, "name")}
          className="bg-white"
        />
      </Field>
      {!company ? (
        <div className="grid gap-4 sm:grid-cols-2">
          <Field id={companyId} label="Company" optional>
            <Input id={companyId} autoComplete="off" maxLength={120} value={org} onChange={(e) => setOrg(e.target.value)} className="bg-white" />
          </Field>
          <Field id={emailId} label="Email" optional error={errors.email}>
            <Input
              id={emailId}
              type="email"
              autoComplete="off"
              spellCheck={false}
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                setErrors((x) => ({ ...x, email: undefined }));
              }}
              aria-invalid={!!errors.email || undefined}
              aria-describedby={errors.email ? `${emailId}-error` : undefined}
              className="bg-white"
            />
          </Field>
        </div>
      ) : null}
      <Field
        id={initialsId}
        label="Initials"
        error={errors.initials}
        help={company ? "1 to 8 letters. They stay with this company on this project for good." : "1 to 4 letters. They stay with this person on this project for good."}
      >
        <Input
          id={initialsId}
          autoComplete="off"
          spellCheck={false}
          maxLength={company ? 8 : 4}
          placeholder="Set from the name"
          value={shownInitials}
          onChange={(e) => {
            setTyped(true);
            setInitials(e.target.value.toUpperCase());
            setErrors((x) => ({ ...x, initials: undefined }));
          }}
          aria-invalid={!!errors.initials || undefined}
          aria-describedby={describedBy(initialsId, "initials")}
          className="w-32 bg-white font-medium uppercase tracking-wide"
        />
      </Field>
      {duplicate ? (
        <div role="alert" className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-sm text-amber-900">
          <span className="flex-1">{duplicate} is already on this project. Add another person with the same name?</span>
          <Button type="button" size="sm" variant="outline" onClick={() => submit(null, true)} disabled={busy}>
            Add anyway
          </Button>
        </div>
      ) : null}
      {errors.form ? (
        <p role="alert" className="text-sm text-rose-700">
          {errors.form}
        </p>
      ) : null}
      <DialogFooter className="gap-2 sm:gap-0">
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy} aria-busy={busy || undefined}>
          {busy ? "Adding…" : company ? "Add company" : "Add person"}
        </Button>
      </DialogFooter>
    </form>
  );
}

/**
 * "Add people": NYA staff (from the NYA list), an outside person, or a company or group.
 * `taken` = initials already used or reserved on the project (the add form's proposal skips
 * them; the server decides). `onAdded(person, how)` after a save ("added" | "reactivated").
 * `onOpenFirmList` (Admins): "Add someone to the NYA list" when nobody matches.
 */
export default function AddPeopleDialog({ open, onOpenChange, api, taken = [], onAdded, onOpenFirmList }) {
  const [kind, setKind] = useState("staff");
  const close = () => onOpenChange(false);
  const added = (person, how) => {
    onAdded(person, how);
    close();
  };
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) setKind("staff");
        onOpenChange(next);
      }}
    >
      <DialogContent className="max-w-xl gap-5 rounded-2xl border-slate-200 bg-white">
        <DialogHeader className="text-left">
          <DialogTitle className="text-base">Add people</DialogTitle>
          <DialogDescription className="text-sm text-slate-600">
            NYA staff come from the NYA list. Outside people and companies are listed on this project only.
          </DialogDescription>
        </DialogHeader>
        <RadioGroup value={kind} onValueChange={setKind} aria-label="Who to add" className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {ADD_PEOPLE_KINDS.map((k) => (
            <label
              key={k.value}
              className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-slate-200 px-3 py-2.5 text-sm transition-colors hover:border-slate-300 has-[[data-state=checked]]:border-sky-600 has-[[data-state=checked]]:bg-sky-50/60"
            >
              <RadioGroupItem value={k.value} className="mt-0.5 border-slate-400 text-sky-700" />
              <span>
                <span className="block font-medium text-slate-900">{k.label}</span>
                <span className="block text-xs text-slate-600">{k.hint}</span>
              </span>
            </label>
          ))}
        </RadioGroup>
        {kind === "staff" ? (
          <StaffForm api={api} onAdded={added} onCancel={close} onOpenFirmList={onOpenFirmList} />
        ) : (
          <OutsideForm key={kind} api={api} kind={kind} taken={taken} onAdded={added} onCancel={close} />
        )}
      </DialogContent>
    </Dialog>
  );
}
