// NYA Files cells (autofill spec): a list of the RFI's ACC files. The cell shows the names, each a
// link that downloads through the attachment file route (the server resolves the opaque ref against
// the RFI's own folder); the editor is a checklist of the RFI's ACC files read now plus the cell's.
import React, { useEffect, useState } from "react";
import { fetchRfiFile, fileErrorText, listRfiFiles, saveBlob } from "@/lib/attachments";
import { FILES_SHOWN, filesChecklist, toggleFile } from "@/lib/autofill";

const LINK =
  "truncate text-left text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-sky-600";

/** The row's RFI id (a review round's row key names its RFI's files). */
const rfiOf = (data) => String(data?.rfiId ?? data?.id ?? "").split("~")[0];

/** The cell: up to FILES_SHOWN names as download links, then "+N". */
export function FilesCell({ value, data, context }) {
  const files = Array.isArray(value) ? value : [];
  if (!files.length) return <span className="text-slate-400">—</span>;
  const download = async (e, f) => {
    e.stopPropagation();
    try {
      saveBlob(await fetchRfiFile(context?.api, { rfiId: rfiOf(data), ref: f.ref }), f.name);
    } catch (err) {
      // the app's download words: disconnected, gone, busy, too large, timed out
      context?.onToast?.(fileErrorText(err, f.name), "error");
    }
  };
  const extra = files.length - FILES_SHOWN;
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-x-2">
      {files.slice(0, FILES_SHOWN).map((f) => (
        <button key={f.ref} type="button" className={LINK} title={`Download ${f.name}`} onClick={(e) => download(e, f)}>
          {f.name}
        </button>
      ))}
      {extra > 0 ? <span className="text-xs text-slate-600" title={files.map((f) => f.name).join("\n")}>+{extra}</span> : null}
    </div>
  );
}

/** The grid editor (popup): tick the RFI's files; Save / Cancel. */
export function FilesCellEditor({ value, onValueChange, api, context, data, colDef }) {
  const [chosen, setChosen] = useState(() => (Array.isArray(value) ? value : []));
  const [listing, setListing] = useState(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    const ctl = new AbortController();
    listRfiFiles(context?.api, rfiOf(data), { signal: ctl.signal })
      .then(setListing)
      .catch(() => setError(true));
    return () => ctl.abort();
  }, [context?.api, data]);
  const items = filesChecklist(listing || [], chosen, listing !== null);
  const pick = (f) => {
    const next = toggleFile(chosen, f);
    setChosen(next);
    context?.onEditorInput?.();
    onValueChange?.(next.length ? next : null);
  };
  return (
    <div className="w-80 rounded-xl border border-slate-200 bg-white p-3 shadow-[0_12px_32px_-8px_rgb(15_23_42/0.25)]">
      <div className="mb-2 text-sm font-semibold">{colDef?.context?.internal?.name}: files from ACC</div>
      {listing === null && !error ? <div className="text-sm text-slate-600">Reading the files in ACC…</div> : null}
      {error ? <div className="text-sm text-amber-800">The files could not be read from ACC; the cell's files are listed.</div> : null}
      <ul className="max-h-64 space-y-1 overflow-auto">
        {items.map((f) => (
          <li key={f.ref}>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={f.checked} onChange={() => pick(f)} />
              <span className="truncate">{f.name}</span>
              {f.gone ? <span className="text-xs text-slate-500">(no longer in ACC)</span> : null}
            </label>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex justify-end gap-2">
        <button type="button" className="rounded px-2 py-1 text-sm" onClick={() => api?.stopEditing?.(true)}>
          Cancel
        </button>
        <button type="button" className="rounded bg-sky-700 px-2 py-1 text-sm text-white" onClick={() => api?.stopEditing?.(false)}>
          Save
        </button>
      </div>
    </div>
  );
}
