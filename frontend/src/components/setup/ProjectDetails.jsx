import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ConfirmDialog, Facts, Note, Section } from "@/components/setup/parts";
import { PROJECT_STATUSES, describeSetupError } from "@/lib/setup";

const TIMEOUT_MS = 8000;
const STATUS_HELP = {
  setup: "Members see “Setup incomplete” until the project is set to Active.",
  active: "Everyone on the project can work with its RFIs.",
  archived: "Hidden from everyone except Admins, and no longer synced.",
};

const statusLabel = (status) => PROJECT_STATUSES.find((s) => s.value === status)?.label ?? "Unknown";

/** Name and status. Admins (`manage_project`) edit; everyone else reads. */
export default function ProjectDetails({ api, project, canEdit, onSaved, onToast }) {
  const nameId = useId();
  const statusId = useId();
  const [name, setName] = useState(project.name || "");
  const [status, setStatus] = useState(project.status);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [confirmArchive, setConfirmArchive] = useState(false);

  const trimmed = name.trim();
  const dirty = trimmed !== (project.name || "") || status !== project.status;
  const nameError = trimmed ? "" : "Enter a project name.";

  const save = async () => {
    setConfirmArchive(false);
    setSaving(true);
    setError("");
    try {
      const changes = {};
      if (trimmed !== project.name) changes.name = trimmed;
      if (status !== project.status) changes.status = status;
      await api.patch("", changes, { timeoutMs: TIMEOUT_MS });
      onToast("Project details saved.", "success");
      await onSaved();
    } catch (err) {
      setError(describeSetupError(err, "Couldn't save the project details — please try again."));
    } finally {
      setSaving(false);
    }
  };

  const submit = (e) => {
    e.preventDefault();
    if (!dirty || nameError || saving) return;
    if (status === "archived" && project.status !== "archived") setConfirmArchive(true);
    else save();
  };

  if (!canEdit) {
    return (
      <Section title="Details">
        <Facts
          rows={[
            { label: "Name", value: project.name || "Untitled project" },
            { label: "Status", value: statusLabel(project.status) },
          ]}
        />
      </Section>
    );
  }

  return (
    <Section title="Details" description="The name everyone sees, and whether the project is in use.">
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_12rem]">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={nameId}>Name</Label>
            <Input
              id={nameId}
              value={name}
              maxLength={200}
              onChange={(e) => setName(e.target.value)}
              aria-invalid={!!nameError || undefined}
              aria-describedby={nameError ? `${nameId}-error` : undefined}
            />
            {nameError ? (
              <p id={`${nameId}-error`} className="text-xs text-rose-700">{nameError}</p>
            ) : null}
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={statusId}>Status</Label>
            <Select value={status ?? ""} onValueChange={setStatus}>
              <SelectTrigger id={statusId} className="bg-white">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {PROJECT_STATUSES.map((s) => (
                  <SelectItem key={s.value} value={s.value}>{s.label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        <p className="text-xs text-slate-500">{STATUS_HELP[status]}</p>
        {error ? <Note tone="error">{error}</Note> : null}
        <div className="flex items-center gap-2">
          <Button type="submit" disabled={!dirty || !!nameError || saving}>
            {saving ? "Saving…" : "Save details"}
          </Button>
          {dirty && !saving ? (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setName(project.name || "");
                setStatus(project.status);
                setError("");
              }}
            >
              Discard changes
            </Button>
          ) : null}
        </div>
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
