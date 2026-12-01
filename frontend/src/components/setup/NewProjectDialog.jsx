import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Note } from "@/components/setup/parts";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { describeSetupError, suggestProjectId, validateProjectId } from "@/lib/setup";

const TIMEOUT_MS = 8000;

/**
 * Admin only: create a project (status "Setting up") from a name and an ID. The ID follows
 * the name until edited by hand. `onCreated(project)` opens it; a failure there is shown here.
 */
export default function NewProjectDialog({ api, open, onOpenChange, onCreated }) {
  const nameId = useId();
  const idId = useId();
  const [name, setName] = useState("");
  const [id, setId] = useState("");
  const [idEdited, setIdEdited] = useState(false);
  const [touched, setTouched] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const returnFocus = useReturnFocus();

  const reset = () => {
    setName("");
    setId("");
    setIdEdited(false);
    setTouched(false);
    setError("");
  };

  const close = (next) => {
    if (saving) return;
    onOpenChange(next);
    if (!next) reset();
  };

  const projectId = idEdited ? id : suggestProjectId(name);
  const nameError = name.trim() ? "" : "Enter a project name.";
  const idError = validateProjectId(projectId) || "";

  const submit = async (e) => {
    e.preventDefault();
    setTouched(true);
    if (nameError || idError || saving) return;
    setSaving(true);
    setError("");
    try {
      const project = await api.post("/api/projects", { id: projectId, name: name.trim() }, { timeoutMs: TIMEOUT_MS });
      await onCreated(project);
      onOpenChange(false);
      reset();
    } catch (err) {
      setError(describeSetupError(err, "Couldn't create the project — please try again."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-w-md gap-5 rounded-2xl border-slate-200 bg-white" {...returnFocus}>
        <DialogHeader className="text-left">
          <DialogTitle className="text-base">New project</DialogTitle>
          <DialogDescription className="text-pretty text-slate-600">
            It starts in Setting up. Next you'll connect ACC, choose the ACC project and add people.
          </DialogDescription>
        </DialogHeader>
        <form id={`${idId}-form`} onSubmit={submit} noValidate className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={nameId}>Name</Label>
            <Input
              id={nameId}
              value={name}
              maxLength={200}
              autoComplete="off"
              onChange={(e) => setName(e.target.value)}
              aria-invalid={(touched && !!nameError) || undefined}
              aria-describedby={touched && nameError ? `${nameId}-error` : undefined}
            />
            {touched && nameError ? <p id={`${nameId}-error`} className="text-xs text-rose-700">{nameError}</p> : null}
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={idId}>Project ID</Label>
            <Input
              id={idId}
              value={projectId}
              maxLength={40}
              autoComplete="off"
              spellCheck={false}
              onChange={(e) => {
                setIdEdited(true);
                setId(e.target.value.toLowerCase());
              }}
              aria-invalid={((touched || idEdited) && !!idError) || undefined}
              aria-describedby={`${idId}-help`}
              className="font-mono text-[13px]"
            />
            <p id={`${idId}-help`} className={`text-xs ${(touched || idEdited) && idError ? "text-rose-700" : "text-slate-500"}`}>
              {(touched || idEdited) && idError ? idError : "Appears in links to the project. Lowercase letters, numbers and hyphens; it can't be changed later."}
            </p>
          </div>
          {error ? <Note tone="error">{error}</Note> : null}
        </form>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={() => close(false)} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" form={`${idId}-form`} disabled={saving}>
            {saving ? "Creating…" : "Create project"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
