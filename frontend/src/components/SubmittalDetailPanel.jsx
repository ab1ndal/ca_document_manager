import React, { useState } from "react";
import { Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge, NyaBadge } from "@/components/Badges";
import ItemDetailShell from "@/components/detail/ItemDetailShell";
import { DownloadMessage, Fact, Facts, FieldList, FileList, LongText, Muted, Section } from "@/components/detail/DetailParts";
import { NotFoundError, TimeoutError, unavailableText } from "@/lib/api";
import { downloadErrorText, fetchItemFile, fetchItemZip, fileErrorText, isBusyError, saveBlob } from "@/lib/attachments";
import { formatCalendarDate, formatDate } from "@/lib/dates";
import { SUBMITTAL, kindUi } from "@/lib/itemKinds";
import {
  fileGroups,
  isDownloadUnavailable,
  revisionsNewestFirst,
  submittalDetailPath,
  submittalDetailRows,
  taskStatusWord,
} from "@/lib/submittalDetail";

const UI = kindUi(SUBMITTAL);

function loadErrorText(e) {
  if (e instanceof NotFoundError) return `This ${UI.countOne} is no longer in this project — it may have been deleted or voided.`;
  if (e instanceof TimeoutError) return `The full ${UI.countOne} is taking too long to load.`;
  if (e?.status === 0) return "Can't reach the server.";
  if (e?.status === 503) return unavailableText(e);
  return `Couldn't load the full ${UI.countOne}.`;
}

const day = (v) => (v ? formatDate(v) : "—");

/** Names in a row, NYA's marked in words. */
function PartyNames({ parties }) {
  const list = Array.isArray(parties) ? parties.filter((p) => p?.name) : [];
  if (!list.length) return <Muted>Nobody right now.</Muted>;
  return (
    <ul className="flex flex-wrap gap-x-4 gap-y-1.5 text-sm text-slate-800">
      {list.map((p, i) => (
        <li key={`${p.name}-${i}`} className="flex items-center gap-1.5">
          <span className={p.isNya ? "font-semibold text-slate-900" : undefined}>{p.name}</span>
          {p.isNya ? <NyaBadge /> : null}
        </li>
      ))}
    </ul>
  );
}

/** "Started Nov 2, 2026 · Done Nov 9, 2026" with what is known. */
function stepDates(step) {
  return [
    step.startedAt ? `Started ${formatDate(step.startedAt)}` : "",
    step.completedAt ? `Done ${formatDate(step.completedAt)}` : "",
    step.dueDate ? `Due ${formatCalendarDate(step.dueDate)}` : "",
  ].filter(Boolean).join(" · ");
}

function Task({ task }) {
  const status = taskStatusWord(task.status);
  const when = [
    task.respondedAt ? `Responded ${formatDate(task.respondedAt)}` : "",
    task.dueDate && !task.respondedAt ? `Due ${formatCalendarDate(task.dueDate)}` : "",
  ].filter(Boolean).join(" · ");
  return (
    <li className="px-4 py-2.5">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-500">
        <span className={`text-sm ${task.isNya ? "font-semibold text-slate-900" : "font-medium text-slate-800"}`}>{task.name}</span>
        {task.isNya ? <NyaBadge /> : null}
        <span>{status}</span>
        {task.response ? <Badge className="border-slate-200 bg-white text-slate-700">{task.response}</Badge> : null}
        {when ? <span className="tabular-nums">{when}</span> : null}
      </p>
      {task.comment ? (
        <p className="mt-1 max-w-[72ch] whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-800">{task.comment}</p>
      ) : null}
    </li>
  );
}

/** Every review round, newest first: its response and dates, then each step's reviewers. */
function ReviewRounds({ revisions, current }) {
  const rounds = revisionsNewestFirst(revisions);
  if (!rounds.length) return <Muted>No review rounds recorded.</Muted>;
  return (
    <ol aria-label="Review rounds" className="space-y-4">
      {rounds.map((rev, i) => {
        const dates = [
          rev.receivedFromSubmitter ? `Received from the submitter ${formatDate(rev.receivedFromSubmitter)}` : "",
          rev.returnedAt ? `Returned ${formatDate(rev.returnedAt)}` : "",
        ].filter(Boolean).join(" · ");
        const isCurrent = typeof rev.number === "number" && rev.number === current;
        return (
          <li key={rev.number ?? `r${i}`} className="rounded-xl border border-slate-200 bg-slate-50/60 px-4 py-3">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <h4 className="text-sm font-semibold text-slate-900">
                {typeof rev.number === "number" ? `Revision ${rev.number}` : "Revision (no number)"}
                {isCurrent ? <span className="ml-1.5 font-medium text-slate-500">current</span> : null}
              </h4>
              {rev.response ? <Badge className="border-slate-200 bg-white text-slate-700">{rev.response}</Badge> : null}
            </div>
            {dates ? <p className="mt-0.5 text-xs text-slate-500 tabular-nums">{dates}</p> : null}
            {(rev.steps || []).length ? (
              <div className="mt-3 space-y-3">
                {rev.steps.map((step, j) => (
                  <div key={step.number ?? `s${j}`} className="space-y-1.5">
                    <p className="text-xs text-slate-600">
                      <span className="font-semibold text-slate-700">
                        {typeof step.number === "number" ? `Step ${step.number}` : "Step"}
                      </span>
                      {" · "}
                      {taskStatusWord(step.status)}
                      {stepDates(step) ? <span className="tabular-nums"> · {stepDates(step)}</span> : null}
                    </p>
                    {(step.tasks || []).length ? (
                      <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
                        {step.tasks.map((t, k) => <Task key={`${t.name}-${k}`} task={t} />)}
                      </ul>
                    ) : (
                      <Muted>No reviewers on this step.</Muted>
                    )}
                  </div>
                ))}
              </div>
            ) : null}
          </li>
        );
      })}
    </ol>
  );
}

/** The files, grouped by revision and category; per-file and all-files downloads. */
function Files({ files, itemId, number, canDownload, api }) {
  const [busy, setBusy] = useState(null);
  const [message, setMessage] = useState(null); // {text, tone}
  const groups = fileGroups(files);

  const run = async (key, work, failText) => {
    setBusy(key);
    setMessage(null);
    try {
      await work();
    } catch (e) {
      // refused by the source or busy: told politely (a status); anything else is an error
      const tone = isBusyError(e) || isDownloadUnavailable(e) ? "warning" : "error";
      setMessage({ text: failText(e), tone });
    } finally {
      setBusy(null);
    }
  };
  const downloadFile = (f) => run(f.ref,
    async () => saveBlob(await fetchItemFile(api, { kind: SUBMITTAL, id: itemId, ref: f.ref }), f.name),
    (e) => fileErrorText(e, f.name, SUBMITTAL));
  const zipName = number || UI.countOne;
  const downloadAll = () => run("zip",
    async () => saveBlob(await fetchItemZip(api, { kind: SUBMITTAL, id: itemId }), `${zipName}.zip`),
    (e) => downloadErrorText(e, number, SUBMITTAL));

  if (files === null || files === undefined) return <Muted>The file list appears here after the next sync.</Muted>;
  if (!groups.length) return <Muted>No files.</Muted>;
  // the zip holds the uploaded files only (the server leaves the others out): count those
  const total = groups.reduce((n, g) => n + g.files.filter((f) => f.uploaded !== false).length, 0);
  return (
    <div className="space-y-4">
      {groups.map((g) => (
        <div key={g.key} className="space-y-1.5">
          <h4 className="text-xs font-semibold text-slate-600">{g.label}</h4>
          <FileList files={g.files} canDownload={canDownload} busy={busy} onDownload={downloadFile} />
        </div>
      ))}
      {canDownload && total > 1 ? (
        <Button type="button" variant="outline" size="sm" onClick={downloadAll} disabled={!!busy}>
          <Download aria-hidden="true" />
          {busy === "zip" ? "Preparing zip…" : `Download all ${total} (.zip)`}
        </Button>
      ) : null}
      <DownloadMessage message={message} />
    </div>
  );
}

/**
 * The submittal's sections under the shared header: NYA's dates, description, ball in court,
 * review rounds, NYA fields, details and files.
 */
function SubmittalBody({ item, detail, row, error, itemId, api, canDownload, nyaFields }) {
  const gap = error ? "Not available right now." : "Loading…";
  const s = item || {};
  const details = submittalDetailRows(s, detail);
  // the table row has only the shown columns: a key it lacks is loading, never "none"
  const has = (key) => !!detail || (row && key in row);

  return (
    <>
      <Facts>
        <Fact label="Received by NYA">{has("receivedByNyaAt") ? day(s.receivedByNyaAt) : "…"}</Fact>
        <Fact label="Responded by NYA">{has("respondedByNyaAt") ? day(s.respondedByNyaAt) : "…"}</Fact>
        <Fact label="Days held">{has("daysHeld") ? (s.daysHeld ?? "—") : "…"}</Fact>
        <Fact label="NYA due">{has("nyaDueDate") ? (s.nyaDueDate ? formatCalendarDate(s.nyaDueDate) : "None") : "…"}</Fact>
      </Facts>

      {s.description ? (
        <Section title="Description">
          <LongText>{s.description}</LongText>
        </Section>
      ) : null}

      <Section title="Ball in court">
        {has("ballInCourt") ? <PartyNames parties={s.ballInCourt} /> : <Muted>{gap}</Muted>}
      </Section>

      <Section title="Review rounds" count={Array.isArray(detail?.revisions) && detail.revisions.length ? detail.revisions.length : undefined}>
        {!detail ? (
          <Muted>{gap}</Muted>
        ) : Array.isArray(detail.revisions) ? (
          <ReviewRounds revisions={detail.revisions} current={s.revision} />
        ) : (
          <Muted>The review rounds appear here after the next sync.</Muted>
        )}
      </Section>

      {nyaFields ? <Section title="NYA fields">{nyaFields}</Section> : null}

      {detail ? (
        <Section title="Details">
          {details.length ? <FieldList rows={details} /> : <Muted>No other details recorded.</Muted>}
        </Section>
      ) : null}

      <Section title="Files">
        {detail ? (
          <Files key={itemId} files={detail.files} itemId={itemId} number={s.number || ""} canDownload={canDownload} api={api} />
        ) : (
          <Muted>{gap}</Muted>
        )}
      </Section>
    </>
  );
}

/** "Submittal 033100-01" (or "No number"), its state, its revision and the title. */
function submittalHeader({ item }) {
  const s = item || {};
  return {
    label: `${UI.noun} ${s.number || UI.noNumber}`,
    badges: (
      <>
        {s.state ? <Badge className="border-slate-200 bg-slate-50 text-slate-700">{s.state}</Badge> : null}
        {typeof s.revision === "number" ? <Badge className="border-slate-200 bg-white text-slate-600">Revision {s.revision}</Badge> : null}
      </>
    ),
    title: s.title || `Untitled ${UI.countOne}`,
    note: null,
  };
}

const SUBMITTAL_SPEC = {
  path: submittalDetailPath,
  item: (detail, row) => detail?.submittal ?? row ?? {},
  header: submittalHeader,
  loadErrorText,
  Body: SubmittalBody,
};

/**
 * Right-side sheet with one whole submittal: the shared detail shell (header, Previous / Next,
 * Accept / Reject bar, toasts, return focus) with the submittal body. Props as the shell's.
 */
export default function SubmittalDetailPanel(props) {
  return <ItemDetailShell {...props} kind={SUBMITTAL} spec={SUBMITTAL_SPEC} />;
}
