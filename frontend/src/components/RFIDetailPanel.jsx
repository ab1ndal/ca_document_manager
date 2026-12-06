import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, ChevronLeft, ChevronRight, Download, FileText, Undo2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge, NewStateBadge } from "@/components/Badges";
import Toaster from "@/components/Toaster";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { useDetailCache, useNeighbourPrefetch } from "@/hooks/useDetailPrefetch";
import { AccDisconnectedError, NotFoundError, TimeoutError, isAbortError, unavailableText } from "@/lib/api";
import {
  attachmentList,
  downloadErrorText,
  REFRESHED_TEXT,
  downloadFileOrRefresh,
  fetchRfiFile,
  fetchRfiZip,
  fileErrorText,
  isBusyError,
  fileMeta,
  listRfiFiles,
  responseFiles,
  saveBlob,
} from "@/lib/attachments";
import { formatCalendarDate, formatDate, formatDateTime } from "@/lib/dates";
import { NAME_MISSING } from "@/lib/fieldCatalog";
import { statusLabel, userName } from "@/lib/labels";
import {
  attachmentSummary,
  changeText,
  collapse,
  commentsNote,
  daysOpen,
  detailRows,
  dueState,
  historyRows,
  involvementText,
  neighbors,
  peopleRows,
  reviewState,
  rfiDetailPath,
  sortResponses,
} from "@/lib/rfiDetail";

const DETAIL_TIMEOUT_MS = 8000;

const DUE_TONE = {
  overdue: "border-rose-200 bg-rose-50 text-rose-800",
  today: "border-amber-200 bg-amber-50 text-amber-900",
  upcoming: "border-slate-200 bg-slate-50 text-slate-700",
};

function loadErrorText(e) {
  if (e instanceof NotFoundError) return "This RFI is no longer in this project — it may have been deleted in ACC.";
  if (e instanceof TimeoutError) return "The full RFI is taking too long to load.";
  if (e?.status === 0) return "Can't reach the server.";
  if (e?.status === 503) return unavailableText(e);
  return "Couldn't load the full RFI.";
}

/**
 * The stored RFI for `rfiId` (database only). `openSeq` changes on every open/step, so a
 * reopened RFI starts from loading and fresh data, never an earlier result or error; within
 * one open, a failed Retry keeps the RFI already shown. A copy in `cache` (prefetched while
 * stepping) is shown at once while the fresh read runs, then replaced by it ("show, then
 * refresh"); every fresh result is put back in `cache`.
 */
function useRfiDetail(api, rfiId, openSeq, cache) {
  const [attempt, setAttempt] = useState(0);
  // `key` = the request a result belongs to; loading is "no result for the current request yet".
  const [res, setRes] = useState({ key: null, session: null, detail: null, error: null });
  const session = rfiId ? `${openSeq}:${rfiId}` : null;
  const key = session ? `${session}#${attempt}` : null;

  useEffect(() => {
    if (!rfiId) return undefined;
    const ctrl = new AbortController();
    const reqSession = `${openSeq}:${rfiId}`;
    const reqKey = `${reqSession}#${attempt}`;
    api
      .get(rfiDetailPath(rfiId), { timeoutMs: DETAIL_TIMEOUT_MS, signal: ctrl.signal })
      .then((detail) => {
        cache.set(rfiId, detail);
        setRes({ key: reqKey, session: reqSession, detail, error: null });
      })
      .catch((error) => {
        if (isAbortError(error)) return;
        setRes((s) => ({ key: reqKey, session: reqSession, detail: s.session === reqSession ? s.detail : null, error }));
      });
    return () => ctrl.abort();
  }, [api, rfiId, openSeq, attempt, cache]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  const loading = !!key && res.key !== key;
  const fresh = session && res.session === session ? res.detail : null;
  const error = res.key === key ? res.error : null;
  return {
    // a held (prefetched) copy only while the fresh read is pending: after an error the panel
    // shows the error alone, never an older copy that looks current
    detail: fresh ?? (session && !error ? cache.get(rfiId) : null),
    error,
    loading,
    // the current request's own detail is in: neighbours may be read ahead
    ready: !!fresh && !loading && !error,
    retry,
  };
}

function Section({ title, count, children }) {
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

function FieldList({ rows }) {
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

function Fact({ label, children }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-slate-500">{label}</dt>
      <dd className="mt-0.5 text-sm font-semibold text-slate-900 tabular-nums">{children}</dd>
    </div>
  );
}

function Muted({ children }) {
  return <p className="text-sm text-slate-500">{children}</p>;
}

function LongText({ children }) {
  return (
    <p className="max-w-[72ch] whitespace-pre-wrap break-words text-[15px] leading-[1.65] text-slate-800">{children}</p>
  );
}

/**
 * Per-file downloads of one RFI: `busy` ("zip" or a file ref), the last message, and `run`
 * for any download. `onRefreshed(files)` gets the re-read folder when a stored name was stale
 * (without it, a stale file is reported as no longer in ACC).
 */
function useFileDownloads(api, rfiId, onRefreshed) {
  const [busy, setBusy] = useState(null);
  const [message, setMessage] = useState(null); // {text, tone: "error" | "warning" | "info"}

  // `work` may resolve to a note for the user (e.g. the list was refreshed).
  const run = async (key, work, failText) => {
    setBusy(key);
    setMessage(null);
    try {
      const note = await work();
      if (note) setMessage({ text: note, tone: "info" });
    } catch (e) {
      setMessage({ text: failText(e), tone: isBusyError(e) ? "warning" : "error" });
    } finally {
      setBusy(null);
    }
  };
  const downloadFile = (f) => run(f.ref,
    async () => {
      // without a list to refresh, a stale file reads "no longer in ACC — reopen the RFI"
      if (!onRefreshed) return void saveBlob(await fetchRfiFile(api, { rfiId, ref: f.ref }), f.name);
      const res = await downloadFileOrRefresh(api, { rfiId, ref: f.ref });
      if (res.blob) return void saveBlob(res.blob, f.name);
      onRefreshed(res.refreshed);
      return REFRESHED_TEXT;
    },
    (e) => fileErrorText(e, f.name));
  return { busy, message, run, downloadFile };
}

export function DownloadMessage({ message }) {
  if (message?.tone === "error") return <p role="alert" className="text-sm text-rose-700">{message.text}</p>;
  // temporary (downloads busy): announced politely, amber like the warning toast
  if (message?.tone === "warning") return <p role="status" className="text-sm text-amber-800">{message.text}</p>;
  if (message?.tone === "info") return <p role="status" className="text-sm text-slate-600">{message.text}</p>;
  return null;
}

/** A bordered list of files, each with its download (when allowed and the file has a ref). */
function FileList({ files, canDownload, busy, onDownload, origin = true, className = "" }) {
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
            {canDownload && f.ref ? (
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

/** One response's own files (synced attachment records tie a file to its response). */
function ResponseFiles({ files, canDownload, api, rfiId }) {
  const { busy, message, downloadFile } = useFileDownloads(api, rfiId);
  return (
    <div className="mt-3 space-y-2">
      <FileList files={files} canDownload={canDownload} busy={busy} onDownload={downloadFile} origin={false} className="bg-white" />
      <DownloadMessage message={message} />
    </div>
  );
}

function Responses({ responses, people, detail, canDownload, api, rfiId }) {
  const list = sortResponses(responses);
  if (!list.length) return <Muted>No responses yet.</Muted>;
  return (
    <ol className="space-y-4">
      {list.map((r, i) => {
        const at = r.updatedAt || r.createdAt;
        const status = statusLabel(r.status);
        const files = responseFiles(detail, r.id);
        return (
          <li key={r.id ?? i} className="rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-3">
            <p className="flex flex-wrap items-baseline gap-x-2 text-xs text-slate-500">
              <span className="text-sm font-semibold text-slate-800">{userName(r.createdBy, people) || "Unknown user"}</span>
              {status ? <span>{status}</span> : null}
              {at ? <time dateTime={at} title={formatDateTime(at)} className="tabular-nums">{formatDate(at)}</time> : null}
            </p>
            <div className="mt-1.5">
              <LongText>{r.text || "No text."}</LongText>
            </div>
            {files.length ? <ResponseFiles files={files} canDownload={canDownload} api={api} rfiId={rfiId} /> : null}
          </li>
        );
      })}
    </ol>
  );
}

const COMMENTS_SHOWN = 4;
const ACTIVITY_SHOWN = 6;

/** "Show all N" / "Show fewer" under a collapsed list. */
function ShowMore({ hidden, expanded, onToggle, controls, noun }) {
  if (!hidden && !expanded) return null;
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={expanded}
      aria-controls={controls}
      className="rounded-md text-sm font-medium text-sky-700 underline-offset-4 hover:text-sky-900 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 focus-visible:ring-offset-2"
    >
      {expanded ? "Show fewer" : `Show ${hidden} older ${noun}`}
    </button>
  );
}

function When({ at }) {
  return (
    <time dateTime={at} title={formatDateTime(at)} className="tabular-nums">
      {formatDateTime(at)}
    </time>
  );
}

/** Synced ACC comments, newest first ({at, who, text, edited, viaEmail}; names already resolved). */
function Comments({ comments }) {
  const [expanded, setExpanded] = useState(false);
  const { shown, hidden } = collapse(comments, expanded, COMMENTS_SHOWN);
  const id = useId();
  return (
    <div className="space-y-2.5">
      <ol id={id} className="divide-y divide-slate-100 rounded-xl border border-slate-200">
        {shown.map((c, i) => (
          <li key={`${c.at}-${i}`} className="px-4 py-2.5">
            <p className="flex flex-wrap items-baseline gap-x-2 text-xs text-slate-500">
              <span className="text-sm font-semibold text-slate-800">{c.who || "Unknown user"}</span>
              <When at={c.at} />
              {c.edited ? <span>edited</span> : null}
              {c.viaEmail ? <span>by email</span> : null}
            </p>
            <p className="mt-1 max-w-[72ch] whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-800">{c.text}</p>
          </li>
        ))}
      </ol>
      <ShowMore hidden={hidden} expanded={expanded} onToggle={() => setExpanded((v) => !v)} controls={id} noun={hidden === 1 ? "comment" : "comments"} />
    </div>
  );
}

/** The ACC activity log, newest first: when (PT), who, what, and the fields that changed. */
function ActivityTimeline({ entries }) {
  const [expanded, setExpanded] = useState(false);
  const { shown, hidden } = collapse(entries, expanded, ACTIVITY_SHOWN);
  const id = useId();
  return (
    <div className="space-y-2.5">
      <ol id={id} className="space-y-3">
        {shown.map((e, i) => {
          const lines = (e.changes || []).map(changeText).filter(Boolean);
          return (
            <li key={`${e.at}-${i}`} className="grid gap-x-4 gap-y-0.5 text-sm sm:grid-cols-[minmax(9.5rem,11rem)_1fr]">
              <span className="text-xs leading-5 text-slate-500 sm:text-sm sm:leading-5">
                <When at={e.at} />
              </span>
              <div className="min-w-0">
                <p className="leading-5 text-slate-800">
                  <span className="font-semibold">{e.who || "Unknown user"}</span>
                  <span className="text-slate-500"> · </span>
                  {e.action}
                </p>
                {lines.length ? (
                  <ul className="mt-0.5 space-y-0.5 text-[13px] leading-5 text-slate-600">
                    {lines.map((t, j) => (
                      <li key={j} className="break-words">{t}</li>
                    ))}
                  </ul>
                ) : null}
              </div>
            </li>
          );
        })}
      </ol>
      <ShowMore hidden={hidden} expanded={expanded} onToggle={() => setExpanded((v) => !v)} controls={id} noun={hidden === 1 ? "entry" : "entries"} />
    </div>
  );
}

function Attachments({ rfi, detail, canDownload, api }) {
  const rfiId = rfi?.id;
  const ident = rfi?.customIdentifier || "";
  const stored = attachmentList(detail, null);
  const { count, note } = attachmentSummary(rfi, stored.map((f) => f.name));
  // Names not synced yet: read the folder once, now that someone opened the RFI.
  const needList = !!(canDownload && rfiId && count > 0 && stored.length === 0);
  const [live, setLive] = useState(null);
  const [listError, setListError] = useState(null);
  const [listTry, setListTry] = useState(0);
  const { busy, message, run, downloadFile } = useFileDownloads(api, rfiId, setLive);

  useEffect(() => {
    if (!needList || live) return undefined;
    const ctrl = new AbortController();
    listRfiFiles(api, rfiId, { signal: ctrl.signal })
      .then((files) => { setLive(files); setListError(null); })
      .catch((e) => { if (!isAbortError(e)) setListError(e); });
    return () => ctrl.abort();
  }, [needList, live, api, rfiId, listTry]);

  const files = attachmentList(detail, live);
  const listing = needList && !live && !listError;
  const total = Math.max(count, files.length);

  const downloadAll = () => run("zip",
    async () => { saveBlob(await fetchRfiZip(api, { rfiId }), `${ident || "rfi"}.zip`); },
    (e) => downloadErrorText(e, ident));

  if (!total) return <Muted>No attachments.</Muted>;
  const perFile = canDownload && files.some((f) => f.ref);
  const showZip = canDownload && rfi?.virtualFolderUrn && (total > 1 || !perFile);
  const zipCount = files.length || total; // the list the user sees, when there is one

  return (
    <div className="space-y-3">
      {files.length ? <FileList files={files} canDownload={canDownload} busy={busy} onDownload={downloadFile} /> : null}
      {listing ? <Muted>Reading the file list from ACC…</Muted> : null}
      {listError ? (
        <div className="flex flex-wrap items-center gap-3 text-sm text-slate-600">
          <p>{listError instanceof AccDisconnectedError
            ? "ACC is disconnected, so the file list can't be read now."
            : "Couldn't read the file list from ACC."}</p>
          <Button type="button" size="sm" variant="outline" onClick={() => { setListError(null); setListTry((n) => n + 1); }}>
            Retry
          </Button>
        </div>
      ) : null}
      {!files.length && !listing && !listError && (live || note) ? (
        <Muted>{live ? "The RFI's attachment folder in ACC has no files." : note}</Muted>
      ) : null}
      {showZip ? (
        <Button type="button" variant="outline" size="sm" onClick={downloadAll} disabled={!!busy}>
          <Download aria-hidden="true" />
          {busy === "zip" ? "Preparing zip…" : zipCount > 1 ? `Download all ${zipCount} (.zip)` : "Download (.zip)"}
        </Button>
      ) : null}
      <DownloadMessage message={message} />
    </div>
  );
}

/** Bottom bar for increment views: where the RFI is placed and why, and the decision on offer. */
function ReviewBar({ placement, onDecide, canDecide, allowDecide, pending }) {
  const state = reviewState(placement);
  if (!state) return null;
  const row = placement.row;
  const busy = !!pending?.[row.id];
  const ident = row.customIdentifier || "this RFI";
  const off = !canDecide || busy;
  const showButtons = allowDecide && state.actions.length > 0;

  return (
    <footer className="shrink-0 border-t border-slate-200 bg-slate-50 px-6 py-3">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 space-y-0.5" aria-live="polite">
          <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-900">
            {state.placement}
            {state.stale ? (
              <Badge className="border-amber-200 bg-amber-50 text-amber-800" title="The evidence changed since this RFI was decided">
                Signals changed
              </Badge>
            ) : null}
          </p>
          {state.reason ? <p className="text-xs text-slate-600"><span className="text-slate-500">Why: </span>{state.reason}</p> : null}
          {state.matchedBy ? <p className="text-xs text-slate-600"><span className="text-slate-500">Matched by: </span>{state.matchedBy}</p> : null}
        </div>
        {showButtons ? (
          <div className="flex shrink-0 gap-2">
            {state.actions.includes("accepted") ? (
              <Button type="button" size="sm" variant="outline" className="border-emerald-200 text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800" disabled={off} onClick={() => onDecide(row, "accepted")} aria-label={`Accept RFI ${ident} into this increment`}>
                <Check className="h-3.5 w-3.5" aria-hidden="true" /> Accept
              </Button>
            ) : null}
            {state.actions.includes("rejected") ? (
              <Button type="button" size="sm" variant="outline" className="border-rose-200 text-rose-700 hover:bg-rose-50 hover:text-rose-800" disabled={off} onClick={() => onDecide(row, "rejected")} aria-label={`Reject RFI ${ident} from this increment`}>
                <X className="h-3.5 w-3.5" aria-hidden="true" /> Reject
              </Button>
            ) : null}
            {state.actions.includes("undo") ? (
              <Button type="button" size="sm" variant="outline" disabled={off} onClick={() => onDecide(row, null)} aria-label={`Undo the decision for RFI ${ident}`}>
                <Undo2 className="h-3.5 w-3.5" aria-hidden="true" /> Undo
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      {showButtons && !canDecide ? (
        <p className="mt-1.5 text-xs text-slate-500">Accept/Reject are paused while showing saved data.</p>
      ) : null}
      {!allowDecide && state.actions.length ? (
        <p className="mt-1.5 text-xs text-slate-500">View only — your PM or team decides which RFIs belong here.</p>
      ) : null}
    </footer>
  );
}

/** Bottom bar for an RFI opened by its number that the current view does not list. */
function NotInViewBar({ view }) {
  return (
    <footer className="shrink-0 border-t border-slate-200 bg-slate-50 px-6 py-3" aria-live="polite">
      <p className="text-sm font-semibold text-slate-900">Not in this view</p>
      <p className="text-xs text-slate-600">
        Opened by its number{view ? ` — ${view} doesn't list it` : ""}, so there is nothing to accept or reject here.
      </p>
    </footer>
  );
}

/**
 * Right-side sheet with one whole RFI. Shows the row it was opened from at once, then the
 * stored detail (GET /rfis/{id}, database only). `list` = the rows it was opened from, in
 * display order, for Previous / Next. Esc / Close return focus to what opened it.
 * `placement` ({bucket, row} in the loaded increment view, or null) adds the review bar: why
 * the RFI is placed there, and Accept / Reject / Undo through the same `onDecide` as the
 * Needs review list (`allowDecide` = permission, `canDecide` = live data, `pending` = in flight).
 * `openSeq` changes per open/step (fresh fetch). `toasts`/`onDismissToast`: the page's messages
 * shown inside the sheet while it is open (a modal hides everything outside it from screen
 * readers, and a click outside would close it). `focusFallbacks` -> where focus goes on close
 * when the opener is gone. `notInView` (opened by its number, not listed in the current view):
 * a note naming the view (a string) instead of the review bar.
 */
export default function RFIDetailPanel({
  open, rfiId, openSeq = 0, row, list, onNavigate, onClose, api, lookups, canDownload,
  placement, onDecide, canDecide = false, allowDecide = false, pending = {},
  toasts = [], onDismissToast, focusFallbacks, notInView = null, nyaFields = null,
}) {
  const detailCache = useDetailCache(api, open);
  const { detail, error, loading, ready, retry } = useRfiDetail(api, open ? rfiId : null, openSeq, detailCache);
  const returnFocus = useReturnFocus(focusFallbacks);
  const contentRef = useRef(null);
  const bodyRef = useRef(null);

  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
  }, [rfiId]);

  const rfi = detail?.rfi ?? row ?? {};
  const people = lookups?.people;
  const nav = neighbors(list, rfiId);
  useNeighbourPrefetch(detailCache, {
    api, open, ready, prevId: nav.prev?.id ?? null, nextId: nav.next?.id ?? null,
    path: rfiDetailPath, timeoutMs: DETAIL_TIMEOUT_MS,
  });
  const due = dueState(rfi);
  const openDays = daysOpen(rfi);
  // Until the stored RFI arrives, the table row only has the configured columns: a field it
  // lacks is "loading" (or "unavailable" after an error), never "none".
  const missing = (key) => !detail && !(row && key in row);
  const gap = error ? "Not available right now." : "Loading…";
  const received = detail?.receivedByNyaAt ?? row?.receivedByNyaAt ?? null;
  const peopleList = peopleRows(rfi, people);
  const details = detail ? detailRows(detail) : [];
  const keyDates = historyRows(rfi, received);
  // null = a sync has not read them yet; names are resolved by the server (no ids)
  const activity = detail?.activity ?? null;
  const comments = detail?.comments ?? null;
  const ident = rfi.customIdentifier || "";
  // why the views list it: NYA's first sighting (conditions mode only; none -> no line)
  const whyHere = involvementText(detail?.involvement);

  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => (next ? null : onClose())}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-slate-900/30 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 motion-reduce:animate-none" />
        <DialogPrimitive.Content
          ref={contentRef}
          tabIndex={-1}
          aria-describedby={undefined}
          onOpenAutoFocus={(e) => {
            returnFocus.onOpenAutoFocus();
            // focus the sheet itself: Esc works at once, Tab reaches the controls in order
            e.preventDefault();
            contentRef.current?.focus();
          }}
          onCloseAutoFocus={returnFocus.onCloseAutoFocus}
          className="fixed inset-y-0 right-0 z-50 flex w-full flex-col border-l border-slate-200 bg-white shadow-[-8px_0_32px_-12px_rgba(15,23,42,0.25)] duration-200 ease-out focus:outline-none data-[state=open]:animate-in data-[state=open]:slide-in-from-right data-[state=closed]:animate-out data-[state=closed]:slide-out-to-right motion-reduce:animate-none sm:w-[min(46rem,92vw)]"
        >
          <header className="shrink-0 border-b border-slate-200 px-6 pb-4 pt-4">
            <div className="flex items-center gap-2">
              <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-slate-600 tabular-nums">RFI {ident || "—"}</span>
                {rfi.status ? <Badge className="border-slate-200 bg-slate-50 text-slate-700">{statusLabel(rfi.status)}</Badge> : null}
                <NewStateBadge state={row?.newState} />
              </div>
              {nav.total > 1 && nav.index >= 0 ? (
                <div className="flex items-center gap-1">
                  <Button type="button" variant="ghost" size="icon" disabled={!nav.prev} onClick={() => onNavigate(nav.prev)} aria-label="Previous RFI" title="Previous RFI">
                    <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                  </Button>
                  <span className="min-w-[4.5rem] text-center text-xs text-slate-500 tabular-nums" aria-live="polite">
                    {nav.index + 1} of {nav.total}
                  </span>
                  <Button type="button" variant="ghost" size="icon" disabled={!nav.next} onClick={() => onNavigate(nav.next)} aria-label="Next RFI" title="Next RFI">
                    <ChevronRight className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
              ) : null}
              <DialogPrimitive.Close asChild>
                <Button type="button" variant="ghost" size="icon" aria-label="Close RFI details" title="Close (Esc)">
                  <X className="h-4 w-4" aria-hidden="true" />
                </Button>
              </DialogPrimitive.Close>
            </div>
            <DialogPrimitive.Title className="mt-2 text-lg font-semibold leading-snug tracking-tight text-balance text-slate-900">
              {rfi.title || "Untitled RFI"}
            </DialogPrimitive.Title>
            {whyHere ? <p className="mt-1 text-xs text-slate-600">{whyHere}</p> : null}
          </header>

          {loading && !detail ? (
            <div className="h-0.5 shrink-0 animate-pulse bg-sky-500 motion-reduce:animate-none" role="progressbar" aria-label="Loading the full RFI" />
          ) : null}

          <div ref={bodyRef} className="min-h-0 flex-1 space-y-7 overflow-y-auto px-6 py-5">
            {error ? (
              <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-900">
                <p className="flex-1">
                  {loadErrorText(error)}
                  {!detail && row && !(error instanceof NotFoundError) ? " Showing the table's copy." : ""}
                </p>
                {error instanceof NotFoundError ? null : (
                  <Button type="button" size="sm" variant="outline" onClick={retry}>Retry</Button>
                )}
              </div>
            ) : null}

            <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-3 sm:grid-cols-4">
              <Fact label="Due (per ACC)">
                {rfi.dueDate ? formatCalendarDate(rfi.dueDate) : "None"}
                {due ? (
                  <span className={`mt-1 flex w-fit rounded-full border px-2 py-0.5 text-[11px] font-semibold ${DUE_TONE[due.kind]}`}>{due.text}</span>
                ) : null}
              </Fact>
              <Fact label="Days open">{openDays === null ? "—" : openDays}</Fact>
              <Fact label="Created">{rfi.createdAt ? formatDate(rfi.createdAt) : "—"}</Fact>
              <Fact label="Received by NYA">{received ? formatDate(received) : "—"}</Fact>
            </dl>

            <Section title="Question">
              {missing("question") ? <Muted>{gap}</Muted> : rfi.question ? <LongText>{rfi.question}</LongText> : <Muted>No question text.</Muted>}
            </Section>

            <Section title="Responses" count={Array.isArray(rfi.responses) ? rfi.responses.length : undefined}>
              {missing("responses") ? <Muted>{gap}</Muted> : <Responses responses={rfi.responses} people={people} detail={detail} canDownload={canDownload} api={api} rfiId={rfi.id} />}
            </Section>

            {rfi.officialResponse ? (
              <Section title="Official response">
                <LongText>{rfi.officialResponse}</LongText>
              </Section>
            ) : null}
            {rfi.suggestedAnswer ? (
              <Section title="Suggested answer">
                <LongText>{rfi.suggestedAnswer}</LongText>
              </Section>
            ) : null}

            <Section title="Comments" count={Array.isArray(comments) && comments.length ? comments.length : undefined}>
              {!detail ? (
                <Muted>{gap}</Muted>
              ) : Array.isArray(comments) && comments.length ? (
                <Comments key={rfiId} comments={comments} />
              ) : (
                <Muted>{commentsNote(rfi, comments)}</Muted>
              )}
            </Section>

            {nyaFields ? <Section title="NYA fields">{nyaFields}</Section> : null}
            <Section title="People">
              {peopleList.length ? <FieldList rows={peopleList} /> : <Muted>{detail ? "No people recorded." : gap}</Muted>}
            </Section>

            {detail ? (
              <Section title="Details">
                {details.length ? <FieldList rows={details} /> : <Muted>No other details recorded.</Muted>}
              </Section>
            ) : null}

            <Section title="Attachments">
              {detail ? (
                <Attachments key={rfi.id} rfi={rfi} detail={detail} canDownload={canDownload} api={api} />
              ) : (
                <Muted>{gap}</Muted>
              )}
            </Section>

            <Section title="History" count={Array.isArray(activity) && activity.length ? activity.length : undefined}>
              {!detail ? (
                <Muted>{gap}</Muted>
              ) : Array.isArray(activity) && activity.length ? (
                <ActivityTimeline key={rfiId} entries={activity} />
              ) : (
                <>
                  {keyDates.length ? (
                    <ol className="space-y-1.5 text-sm">
                      {keyDates.map((h) => (
                        <li key={h.label} className="grid grid-cols-[minmax(7rem,10rem)_1fr] gap-x-4">
                          <span className="text-slate-500">{h.label}</span>
                          <time dateTime={h.at} className="text-slate-800 tabular-nums">{formatDateTime(h.at)}</time>
                        </li>
                      ))}
                    </ol>
                  ) : null}
                  <Muted>
                    {Array.isArray(activity)
                      ? "ACC has no activity recorded for this RFI."
                      : "The full ACC activity log appears here after the next sync."}
                  </Muted>
                </>
              )}
            </Section>
          </div>

          <Toaster toasts={toasts} onDismiss={onDismissToast} inline />
          <ReviewBar placement={placement} onDecide={onDecide} canDecide={canDecide} allowDecide={allowDecide} pending={pending} />
          {!placement && notInView !== null ? <NotInViewBar view={notInView} /> : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
