import React, { useId, useState } from "react";
import { FileUp, Loader } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { importFirmCsv } from "@/lib/api";
import { csvChangedText, csvImportedText, csvPreviewLines, describeFirmError } from "@/lib/firmPeople";

const SAMPLE = 8;

function Names({ title, names, more }) {
  if (!names?.length) return null;
  return (
    <div>
      <p className="text-xs font-medium text-slate-600">{title}</p>
      <p className="mt-0.5 text-sm text-slate-800">
        {names.slice(0, SAMPLE).join(", ")}
        {names.length > SAMPLE || more ? <span className="text-slate-500"> and others</span> : null}
      </p>
    </div>
  );
}

/**
 * The Entra admin center's "Download users" file: choose it, "Check the file" (a preview that
 * writes nothing), then "Import". The file goes as the raw body both times (never multipart).
 * `onImported(message)` after an import (the page reloads the list and toasts the message). The
 * caller mounts it only while open, so every opening starts from "choose a file".
 */
export default function FirmImportDialog({ open, onOpenChange, api, onImported }) {
  const [file, setFile] = useState(null);
  const [step, setStep] = useState("pick"); // pick | checking | preview | importing
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const inputId = useId();

  const check = async () => {
    if (!file) return;
    setStep("checking");
    setError("");
    try {
      const res = await importFirmCsv(api, file, false);
      setPreview(res?.preview || null);
      setStep("preview");
    } catch (e) {
      setError(describeFirmError(e, "Couldn't check the file. Please try again."));
      setStep("pick");
    }
  };

  const run = async () => {
    setStep("importing");
    setError("");
    try {
      const res = await importFirmCsv(api, file, true);
      if (res?.error) {
        setError(res.error === "lease_lost"
          ? "Another refresh started meanwhile, so nothing was imported. Try again in a minute."
          : "The import didn't finish. Nothing was changed. Please try again.");
        setStep("preview");
        return;
      }
      const changed = csvChangedText(preview, res?.preview);
      onImported?.([csvImportedText(res?.applied), changed].filter(Boolean).join(" "));
      onOpenChange(false);
    } catch (e) {
      setError(describeFirmError(e, "Couldn't import the file. Please try again."));
      setStep("preview");
    }
  };

  const busy = step === "checking" || step === "importing";
  const lines = csvPreviewLines(preview);

  return (
    <Dialog open={open} onOpenChange={(v) => (busy ? null : onOpenChange(v))}>
      <DialogContent className="max-w-lg rounded-2xl border-slate-200 p-0">
        <DialogHeader className="px-6 pb-2 pt-5">
          <DialogTitle className="text-base">Upload the users file</DialogTitle>
          <DialogDescription className="text-pretty text-slate-600">
            In Microsoft Entra: Users &gt; All users &gt; Download users. Only names, emails, job titles, departments and
            account states are read; nothing else is kept.
          </DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-4 px-6 py-2">
          <div className="flex flex-col gap-1.5">
            <label htmlFor={inputId} className="text-sm font-medium text-slate-800">Users file (.csv)</label>
            <input
              id={inputId}
              type="file"
              accept=".csv,text/csv"
              disabled={busy}
              onChange={(e) => {
                setFile(e.target.files?.[0] || null);
                setPreview(null);
                setError("");
                setStep("pick");
              }}
              className="text-sm text-slate-700 file:mr-3 file:rounded-md file:border file:border-slate-200 file:bg-white file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-slate-800 hover:file:bg-slate-50"
            />
          </div>
          <div aria-live="polite" className="flex flex-col gap-3">
            {busy ? (
              <p role="status" className="flex items-center gap-2 text-sm text-slate-600">
                <Loader className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
                {step === "checking" ? "Checking the file…" : "Importing…"}
              </p>
            ) : null}
            {preview && step !== "checking" ? (
              <div className="flex flex-col gap-3 rounded-lg border border-nya-rule bg-nya-ground/60 px-4 py-3" data-testid="csv-preview">
                {lines.map((l) => <p key={l} className="text-sm text-slate-800">{l}</p>)}
                <Names title="New" names={preview.adds} />
                <Names title="Now disabled" names={preview.disabled} />
              </div>
            ) : null}
          </div>
          {error ? <p role="alert" className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900">{error}</p> : null}
        </div>
        <DialogFooter className="gap-2 px-6 pb-5 pt-3">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>Cancel</Button>
          {preview ? (
            <Button type="button" onClick={run} disabled={busy}>Import</Button>
          ) : (
            <Button type="button" onClick={check} disabled={!file || busy}>
              <FileUp aria-hidden="true" />
              Check the file
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
