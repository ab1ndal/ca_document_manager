import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { addFirmPerson } from "@/lib/api";
import { describeFirmError } from "@/lib/firmPeople";

/**
 * "Add a person" (Admins): someone not in Microsoft Entra yet. Email and name; initials optional
 * (derived when left empty). The next Entra refresh links them by their sign-in email. The
 * caller mounts it only while open, so every opening starts empty.
 */
export default function FirmAddDialog({ open, onOpenChange, api, onAdded }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [initials, setInitials] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ids = { email: useId(), name: useId(), initials: useId(), hint: useId() };

  const submit = async (e) => {
    e.preventDefault();
    if (!email.trim() || !name.trim()) {
      setError("Enter an email and a name.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const person = await addFirmPerson(api, { email: email.trim(), name: name.trim(), initials: initials.trim().toUpperCase() || null });
      onAdded?.(person);
      onOpenChange(false);
    } catch (err) {
      setError(describeFirmError(err, "Couldn't add them. Please try again."));
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(v) => (busy ? null : onOpenChange(v))}>
      <DialogContent className="max-w-md rounded-2xl border-slate-200 p-0">
        <form onSubmit={submit} noValidate>
          <DialogHeader className="px-6 pb-2 pt-5">
            <DialogTitle className="text-base">Add a person to the NYA list</DialogTitle>
            <DialogDescription className="text-pretty text-slate-600">
              For someone who isn&apos;t in Microsoft Entra yet. The next Entra refresh links them by their email.
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-col gap-3 px-6 py-2">
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.email} className="text-sm font-medium text-slate-800">Email</label>
              <Input id={ids.email} type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={320} />
            </div>
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.name} className="text-sm font-medium text-slate-800">Name</label>
              <Input id={ids.name} autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />
            </div>
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.initials} className="text-sm font-medium text-slate-800">Initials <span className="font-normal text-slate-500">(optional)</span></label>
              <Input id={ids.initials} autoComplete="off" value={initials} onChange={(e) => setInitials(e.target.value)} maxLength={4} className="w-28 uppercase" aria-describedby={ids.hint} />
              <p id={ids.hint} className="text-xs text-slate-600">Left empty, they&apos;re made from the name. Initials stay with one person for good.</p>
            </div>
            {error ? <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900">{error}</p> : null}
          </div>
          <DialogFooter className="gap-2 px-6 pb-5 pt-3">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={busy}>{busy ? "Adding…" : "Add to the NYA list"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
