import React, { useEffect, useId, useState } from "react";
import { Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/Badges";
import ItemDetailShell from "@/components/detail/ItemDetailShell";
import {
  DownloadMessage,
  Fact,
  Facts,
  FieldList,
  FileList,
  LongText,
  Muted,
  Section,
  When,
} from "@/components/detail/DetailParts";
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
  listRfiFiles,
  responseFiles,
  saveBlob,
} from "@/lib/attachments";
import { formatCalendarDate, formatDate, formatDateTime } from "@/lib/dates";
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
  nyaDueChip,
  involvementText,
  peopleRows,
  rfiDetailPath,
  sortResponses,
} from "@/lib/rfiDetail";

// shared with every kind's panel (DetailParts); still importable from here
export { DownloadMessage };

const DUE_TONE = {
  overdue: "border-rose-200 bg-rose-50 text-rose-800",
  today: "border-amber-200 bg-amber-50 text-amber-900",
  upcoming: "border-slate-200 bg-slate-50 text-slate-700",
  answered: "border-slate-200 bg-white text-slate-600",
};

function loadErrorText(e) {
  if (e instanceof NotFoundError) return "This RFI is no longer in this project — it may have been deleted in ACC.";
  if (e instanceof TimeoutError) return "The full RFI is taking too long to load.";
  if (e?.status === 0) return "Can't reach the server.";
  if (e?.status === 503) return unavailableText(e);
  return "Couldn't load the full RFI.";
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

/**
 * The RFI's sections under the shared header: due / days open / created / received, question,
 * responses, comments, NYA fields, people, details, attachments and history.
 */
function RfiBody({ item: rfi, detail, row, error, itemId: rfiId, api, lookups, canDownload, nyaFields }) {
  const people = lookups?.people;
  // Due chips only while the RFI is awaiting NYA (the server's `nyaAwaiting`: "With NYA now"
  // and not answered this round); unknown until the stored RFI arrives -> no chip
  const awaiting = typeof detail?.nyaAwaiting === "boolean" ? detail.nyaAwaiting : null;
  const due = awaiting === true ? dueState(rfi) : null;
  const openDays = daysOpen(rfi);
  // Until the stored RFI arrives, the table row only has the configured columns: a field it
  // lacks is "loading" (or "unavailable" after an error), never "none".
  const missing = (key) => !detail && !(row && key in row);
  const gap = error ? "Not available right now." : "Loading…";
  const received = detail?.receivedByNyaAt ?? row?.receivedByNyaAt ?? null;
  // the two due dates: ours (Received by NYA + the review time, from the server) and ACC's
  const ourDue = detail?.nyaReviewDue ?? row?.nyaReviewDue ?? null;
  const responded = detail?.respondedByNyaAt ?? row?.respondedByNyaAt ?? null;
  const ourState = ourDue
    ? nyaDueChip({ status: rfi.status, dueDate: ourDue, awaiting, respondedAt: responded })
    : null;
  const peopleList = peopleRows(rfi, people);
  const details = detail ? detailRows(detail) : [];
  const keyDates = historyRows(rfi, received);
  // null = a sync has not read them yet; names are resolved by the server (no ids)
  const activity = detail?.activity ?? null;
  const comments = detail?.comments ?? null;

  return (
    <>
      <Facts>
        <Fact label="NYA due (calculated)">
          {ourDue ? formatCalendarDate(ourDue) : missing("nyaReviewDue") ? (error ? "—" : "…") : "None"}
          {ourState ? (
            <span className={`mt-1 flex w-fit rounded-full border px-2 py-0.5 text-[11px] font-semibold ${DUE_TONE[ourState.kind]}`}>{ourState.text}</span>
          ) : null}
        </Fact>
        <Fact label="Due (ACC)">
          {rfi.dueDate ? formatCalendarDate(rfi.dueDate) : "None"}
          {due ? (
            <span className={`mt-1 flex w-fit rounded-full border px-2 py-0.5 text-[11px] font-semibold ${DUE_TONE[due.kind]}`}>{due.text}</span>
          ) : null}
        </Fact>
        <Fact label="Days open">{openDays === null ? "—" : openDays}</Fact>
        <Fact label="Created">{rfi.createdAt ? formatDate(rfi.createdAt) : "—"}</Fact>
        <Fact label="Received by NYA">{received ? formatDate(received) : "—"}</Fact>
      </Facts>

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
    </>
  );
}

/** The RFI header: "RFI 05221", its status, the title and why the views list it. */
function rfiHeader({ item: rfi, detail }) {
  const ident = rfi.customIdentifier || "";
  return {
    label: `RFI ${ident || "—"}`,
    badges: rfi.status ? <Badge className="border-slate-200 bg-slate-50 text-slate-700">{statusLabel(rfi.status)}</Badge> : null,
    title: rfi.title || "Untitled RFI",
    // why the views list it: NYA's first sighting (conditions mode only; none -> no line)
    note: involvementText(detail?.involvement),
  };
}

const RFI_SPEC = {
  path: rfiDetailPath,
  item: (detail, row) => detail?.rfi ?? row ?? {},
  header: rfiHeader,
  loadErrorText,
  Body: RfiBody,
};

/**
 * Right-side sheet with one whole RFI: the shared detail shell (`ItemDetailShell`: header,
 * Previous / Next, review bar, toasts, return focus) with the RFI body. Props as the shell's;
 * the RFI's id is `rfiId`.
 */
export default function RFIDetailPanel({ rfiId, ...props }) {
  return <ItemDetailShell {...props} kind="rfi" spec={RFI_SPEC} itemId={rfiId} />;
}
