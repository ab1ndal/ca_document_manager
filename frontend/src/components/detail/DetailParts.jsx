// The building blocks every detail panel body uses (RFIs, submittals): section headings, label /
// value lists, the facts strip, long text, file lists and the download message. Kind-neutral.
import React from "react";
import { Download, FileText } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/Badges";
import { fileMeta } from "@/lib/attachments";
import { formatDateTime } from "@/lib/dates";
import { NAME_MISSING } from "@/lib/fieldCatalog";

export function Section({ title, count, children }) {
  return (
    <section className="space-y-2.5">
      <h3 className="text-sm font-semibold text-slate-900">
        {title}
        {count !== undefined ? <span className="ml-1.5 font-medium text-slate-500 tabular-nums">{count}</span> : null}
      </h3>
      {children}
    </section>
  );
}

export function FieldList({ rows }) {
  return (
    <dl className="grid grid-cols-[minmax(7rem,10rem)_1fr] gap-x-4 gap-y-1.5 text-sm">
      {rows.map((r) => (
        <React.Fragment key={r.label}>
          <dt className="text-slate-500">
            {r.label}
            {r.unnamed ? (
              <>
                {" "}
                <Badge className="ml-0.5 border-amber-200 bg-amber-50 align-middle text-amber-800" title={r.hint}>
                  {NAME_MISSING}
                </Badge>
                <span className="sr-only"> — {r.hint}</span>
              </>
            ) : null}
          </dt>
          <dd className="min-w-0 break-words text-slate-800">{r.value}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

/** The facts strip at the top of a body (`children` = its `Fact`s). */
export function Facts({ children }) {
  return (
    <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-3 sm:grid-cols-4">
      {children}
    </dl>
  );
}

export function Fact({ label, children }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="mt-0.5 text-sm font-semibold text-slate-900 tabular-nums">{children}</dd>
    </div>
  );
}

export function Muted({ children }) {
  return <p className="text-sm text-slate-500">{children}</p>;
}

export function LongText({ children }) {
  return (
    <p className="max-w-[72ch] whitespace-pre-wrap break-words text-[15px] leading-[1.65] text-slate-800">{children}</p>
  );
}

export function When({ at }) {
  return (
    <time dateTime={at} title={formatDateTime(at)} className="tabular-nums">
      {formatDateTime(at)}
    </time>
  );
}

export function DownloadMessage({ message }) {
  if (message?.tone === "error") return <p role="alert" className="text-sm text-rose-700">{message.text}</p>;
  // temporary (downloads busy) or refused by the source: announced politely, amber like the
  // warning toast
  if (message?.tone === "warning") return <p role="status" className="text-sm text-amber-800">{message.text}</p>;
  if (message?.tone === "info") return <p role="status" className="text-sm text-slate-600">{message.text}</p>;
  return null;
}

/**
 * A bordered list of files, each with its download (when allowed, the file has a ref and is
 * uploaded: `uploaded: false` = listed by the source, not received yet).
 */
export function FileList({ files, canDownload, busy, onDownload, origin = true, className = "" }) {
  return (
    <ul className={`divide-y divide-slate-100 rounded-xl border border-slate-200 ${className}`}>
      {files.map((f, i) => {
        const meta = fileMeta(f, { origin });
        const mine = busy === f.ref;
        return (
          <li key={f.ref || `${f.name}-${i}`} className="flex items-center gap-3 py-2 pl-3 pr-2">
            <FileText className="h-4 w-4 shrink-0 text-slate-400" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <p className="break-words text-sm text-slate-800">{f.name}</p>
              {meta ? <p className="text-xs text-slate-500 tabular-nums">{meta}</p> : null}
            </div>
            {canDownload && f.ref && f.uploaded !== false ? (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="shrink-0 text-slate-700"
                onClick={() => onDownload(f)}
                disabled={!!busy}
                aria-label={`Download ${f.name}`}
              >
                <Download aria-hidden="true" />
                {mine ? "Downloading…" : "Download"}
              </Button>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
