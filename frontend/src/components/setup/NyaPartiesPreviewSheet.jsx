import React, { useCallback, useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Note } from "@/components/setup/parts";
import { NYA_WORDS, describeNyaError, isPreviewStale, previewLines } from "@/lib/nyaParties";

// The server waits up to 45 s for both sync locks (`nya_settings.LOCK_WAIT`), then answers
// `sync_running`; 60 s leaves a margin for the writes after it.
export const APPLY_TIMEOUT_MS = 60000;

function Examples({ title, items }) {
  if (!items?.length) return null;
  return (
    <div className="flex flex-col gap-1">
      <h4 className="text-sm font-medium text-slate-900">{title}</h4>
      <ul className="flex flex-col gap-1 text-sm text-slate-700">
        {items.map((x, i) => (
          <li key={`${x.number}-${i}`}>
            {x.number ? (
              <a className="underline underline-offset-2" href={`?rfi=${encodeURIComponent(x.number)}&show=all`} target="_blank" rel="noreferrer">
                RFI {x.number}
              </a>
            ) : "RFI"}
            {x.title ? <span className="text-slate-500"> · {x.title}</span> : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

/**
 * The "What counts as NYA" preview: counts per document type and examples (numbers and
 * titles, never ids), then Apply (disabled until the preview loaded). A stale preview (409
 * `preview_stale`) is run again. `answers` ("on" | "off" | null): the "answers by any NYA
 * person" switch changed in this edit (its own line first).
 */
export default function NyaPartiesPreviewSheet({ open, onOpenChange, api, doc, version, onApplied, answers = null }) {
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const run = useCallback(async () => {
    setPreview(null);
    setError("");
    try {
      setPreview(await api.post("/settings/nya/preview", { doc }, { timeoutMs: 60000 }));
    } catch (err) {
      setError(describeNyaError(err));
    }
  }, [api, doc]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- preview on open
    if (open) run();
  }, [open, run]);

  const apply = async () => {
    setBusy(true);
    setError("");
    try {
      const out = await api.put("/settings/nya", { version, doc, previewHash: preview.previewHash }, { timeoutMs: APPLY_TIMEOUT_MS });
      onApplied?.(out);
    } catch (err) {
      setError(describeNyaError(err));
      if (isPreviewStale(err)) run();
    } finally {
      setBusy(false);
    }
  };

  const rfi = preview?.kinds?.rfi;
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>Review changes</SheetTitle>
          <SheetDescription>{NYA_WORDS.title}</SheetDescription>
        </SheetHeader>
        <div className="flex flex-col gap-4 px-4 pb-6">
          {error ? <Note tone="error">{error}</Note> : null}
          {!preview && !error ? (
            <p className="flex items-center gap-2 text-sm text-slate-600"><Loader2 className="size-4 animate-spin" aria-hidden /> Counting what changes...</p>
          ) : null}
          {preview ? (
            <>
              <ul className="flex flex-col gap-1 text-sm text-slate-900">
                {previewLines(preview, { answers }).map((l) => <li key={l}>{l}</li>)}
              </ul>
              {rfi && !rfi.ruleUsesNya ? <Note tone="info">{NYA_WORDS.ruleNotUsed}</Note> : null}
              <Examples title="RFIs that start counting" items={rfi?.examples} />
              <Examples title="RFIs whose Received by NYA changes" items={rfi?.receivedExamples} />
              <p className="text-sm font-semibold text-slate-900">{NYA_WORDS.sticky}</p>
            </>
          ) : null}
          <div className="flex gap-2">
            <Button onClick={apply} disabled={!preview || busy}>{busy ? "Applying..." : "Apply"}</Button>
            <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
