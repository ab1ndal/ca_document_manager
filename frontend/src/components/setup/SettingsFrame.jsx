import React, { useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Note, Section } from "@/components/setup/parts";
import { settingsReadOnlyNote } from "@/lib/conditionsSetup";

/**
 * Shared shell of the three condition-setting sections: heading, load states, the read-only
 * note, and the Save / Discard bar. `children(editable)` renders once the document has loaded.
 *   settings  the useSettingsDoc result      canEdit  can(project, "edit_settings")
 *   dirty / problem  from the section; `onSave()` resolves to null or a message
 */
export default function SettingsFrame({ title, description, settings, canEdit, dirty, problem, onSave, onDiscard, onToast, children }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (settings.state === "loading") {
    return (
      <Section title={title} description={description}>
        <div className="flex flex-col gap-2.5" aria-busy="true" aria-label={`Loading ${title}`}>
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-4 w-2/3 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
          ))}
        </div>
      </Section>
    );
  }
  if (settings.state === "error") {
    return (
      <Section title={title} description={description}>
        <Note tone="error">
          {settings.error}{" "}
          <button type="button" className="font-medium underline underline-offset-2" onClick={settings.reload}>
            Try again
          </button>
        </Note>
      </Section>
    );
  }

  const note = settingsReadOnlyNote(canEdit, settings.mode);
  const editable = note === null;

  const save = async () => {
    setBusy(true);
    setError("");
    const message = await onSave();
    setBusy(false);
    if (message) setError(message);
    else onToast?.("Saved", "success");
  };

  return (
    <Section title={title} description={description}>
      <div className="flex flex-col gap-4">
        {note ? <Note tone="info">{note}</Note> : null}
        {children(editable)}
        {error ? (
          <Note tone="error">
            {error}{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={settings.reload}>
              Reload
            </button>
          </Note>
        ) : null}
        {editable ? (
          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={save} disabled={busy || !dirty || !!problem} aria-busy={busy || undefined}>
              {busy ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" /> : null}
              Save
            </Button>
            <Button variant="outline" onClick={onDiscard} disabled={busy || !dirty}>
              Discard changes
            </Button>
            {dirty && problem ? <span className="text-sm text-rose-700">{problem}</span> : null}
          </div>
        ) : null}
      </div>
    </Section>
  );
}
