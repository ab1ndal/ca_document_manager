import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ConfirmDialog, Facts, Note, Section } from "@/components/setup/parts";
import { PROJECT_STATUSES, describeSetupError, patchProjectStatus } from "@/lib/setup";

const STATUS_HELP = {
  setup: "Members see “Setup incomplete” until the project is set to Active.",
  active: "Everyone on the project can work with its RFIs.",
  archived: "Hidden from everyone except Admins, and no longer synced.",
};

const statusLabel = (status) => PROJECT_STATUSES.find((s) => s.value === status)?.label ?? "Unknown";

/**
 * Project status (Setting up / Active / Archived), at the bottom of the setup page. Admins
 * (`manage_project`) change it with the project PATCH (audited server-side); archiving asks
 * first. Everyone else reads it.
 */
export default function ProjectStatusSection({ api, project, canEdit, onSaved, onToast }) {
  const statusId = useId();
  const helpId = useId();
  const [status, setStatus] = useState(project.status);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [confirmArchive, setConfirmArchive] = useState(false);
  const dirty = status !== project.status;

  const save = async () => {
    setConfirmArchive(false);
    setSaving(true);
    setError("");
    try {
      await patchProjectStatus(api, status);
      onToast(`Project status set to ${statusLabel(status)}.`, "success");
      await onSaved();
    } catch (err) {
      setError(describeSetupError(err, "Couldn't save the project status — please try again."));
    } finally {
      setSaving(false);
    }
  };

  const submit = (e) => {
    e.preventDefault();
    if (!dirty || saving) return;
    if (status === "archived" && project.status !== "archived") setConfirmArchive(true);
    else save();
  };

  if (!canEdit) {
    return (
      <Section id="project-status" title="Project status">
        <Facts rows={[{ label: "Status", value: statusLabel(project.status) }]} />
        <p className="mt-2 text-xs text-slate-500">{STATUS_HELP[project.status]}</p>
      </Section>
    );
  }

  return (
    <Section
      id="project-status"
      title="Project status"
      description="Whether the project is in use. Archiving hides it from everyone except Admins and stops syncing; its data is kept."
    >
      <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
        <div className="flex flex-wrap items-end gap-3">
          <div className="flex w-48 flex-col gap-1.5">
            <Label htmlFor={statusId}>Status</Label>
            <Select value={status ?? ""} onValueChange={setStatus}>
              <SelectTrigger id={statusId} className="bg-white" aria-describedby={helpId}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {PROJECT_STATUSES.map((s) => (
                  <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button
            type="submit"
            variant={status === "archived" && dirty ? "outline" : "default"}
            className={status === "archived" && dirty ? "border-rose-200 text-rose-700 hover:bg-rose-50 hover:text-rose-800" : undefined}
            disabled={!dirty || saving}
          >
            {saving ? "Saving…" : status === "archived" && dirty ? "Archive project" : "Save status"}
          </Button>
          {dirty && !saving ? (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setStatus(project.status);
                setError("");
              }}
            >
              Discard changes
            </Button>
          ) : null}
        </div>
        <p id={helpId} className="text-xs text-slate-500">{STATUS_HELP[status]}</p>
        {error ? <Note tone="error">{error}</Note> : null}
      </form>
      <ConfirmDialog
        open={confirmArchive}
        onOpenChange={setConfirmArchive}
        title="Archive this project?"
        confirmLabel="Archive project"
        destructive
        busy={saving}
        onConfirm={save}
      >
        <p>Only Admins will see it, and it stops syncing with ACC. Its data is kept — an Admin can set it back to Active later.</p>
      </ConfirmDialog>
    </Section>
  );
}
