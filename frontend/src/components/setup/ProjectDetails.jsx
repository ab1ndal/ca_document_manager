import React, { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Facts, Note, Section } from "@/components/setup/parts";
import { describeSetupError } from "@/lib/setup";

const TIMEOUT_MS = 8000;

/**
 * The project's name. Admins (`manage_project`) edit; everyone else reads. The status has its
 * own section at the bottom of the page (ProjectStatusSection).
 */
export default function ProjectDetails({ api, project, canEdit, onSaved, onToast }) {
  const nameId = useId();
  const [name, setName] = useState(project.name || "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const trimmed = name.trim();
  const dirty = trimmed !== (project.name || "");
  const nameError = trimmed ? "" : "Enter a project name.";

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      await api.patch("", { name: trimmed }, { timeoutMs: TIMEOUT_MS });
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
    save();
  };

  if (!canEdit) {
    return (
      <Section id="details" title="Details">
        <Facts rows={[{ label: "Name", value: project.name || "Untitled project" }]} />
      </Section>
    );
  }

  return (
    <Section id="details" title="Details" description="The name everyone sees.">
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        <div className="flex max-w-xl flex-col gap-1.5">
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
                setError("");
              }}
            >
              Discard changes
            </Button>
          ) : null}
        </div>
      </form>
    </Section>
  );
}
