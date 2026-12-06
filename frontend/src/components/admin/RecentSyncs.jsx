import React, { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isAbortError } from "@/lib/api";
import {
  describeAdminError, fetchSyncRun, fetchSyncRuns, fetchSyncSummary, formatDuration, fullSyncDays,
  ptText, relativeAge, syncRunStatus,
} from "@/lib/admin";
import { cn } from "@/lib/utils";
import { ErrorLine, Loading, Section } from "./parts";

const KINDS = { incremental: "Incremental", full: "Full" };
const TRIGGERS = {
  scheduled: "Scheduled", manual: "Sync now", on_open: "On open", reconnect: "Reconnect",
  after_rules: "After a rule change", cli: "Command line",
};
const CHANGED_MARK = 100; // a full sync changing more than this many RFIs is worth a look
const STATUS_TONE = { Failed: "text-red-800", "Stopped (no heartbeat)": "text-amber-900", "Done with warnings": "text-amber-900" };
const selectClass =
  "h-8 rounded-md border border-nya-rule bg-white px-2 text-sm text-slate-900 focus-visible:outline-2 focus-visible:-outline-offset-1 focus-visible:outline-nya-ink";
const thClass = "whitespace-nowrap px-4 py-2 font-medium";
const dayFmt = new Intl.DateTimeFormat("en-US", { timeZone: "UTC", weekday: "short", month: "short", day: "numeric" });
const dayText = (ymd) => dayFmt.format(new Date(`${ymd}T12:00:00Z`));

function When({ at }) {
  return <span title={ptText(at)}>{relativeAge(at) || "–"}</span>;
}

/** Named numbers of a run's detail (counts, durations, ACC calls) as a small list. */
function Pairs({ title, data, format = (v) => v }) {
  const entries = Object.entries(data || {});
  if (!entries.length) return null;
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <h4 className="text-xs font-semibold text-slate-700">{title}</h4>
      <dl className="grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5 text-xs">
        {entries.map(([k, v]) => (
          <React.Fragment key={k}>
            <dt className="break-words text-slate-600">{k}</dt>
            <dd className="text-right tabular-nums text-slate-900">{typeof v === "object" ? JSON.stringify(v) : format(v)}</dd>
          </React.Fragment>
        ))}
      </dl>
    </div>
  );
}

const warningText = (w) => (typeof w === "string" ? w : w?.message || JSON.stringify(w));

/** A run's detail (`/sync-runs/{id}`), read when its row opens. */
function RunDetail({ api, id }) {
  const [state, setState] = useState({ data: null, error: null });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    fetchSyncRun(api, id, { signal: ctrl.signal })
      .then((data) => setState({ data, error: null }))
      .catch((e) => { if (!isAbortError(e)) setState({ data: null, error: e }); });
    return () => ctrl.abort();
  }, [api, id, attempt]);
  if (state.error) return <ErrorLine message={describeAdminError(state.error, "this sync's details")} onRetry={() => { setState({ data: null, error: null }); setAttempt((n) => n + 1); }} />;
  const d = state.data;
  if (!d) return <Loading label="Loading this sync's details…" />;
  return (
    <div className="flex flex-col gap-3 text-sm">
      {d.platformProjectName ? <p className="text-xs text-slate-600">ACC project: {d.platformProjectName}</p> : null}
      {d.error ? <p className="max-w-[80ch] whitespace-pre-wrap break-words text-red-900">{d.error}</p> : null}
      {d.warnings?.length ? (
        <div className="flex flex-col gap-1">
          <h4 className="text-xs font-semibold text-slate-700">Warnings</h4>
          <ul className="list-disc pl-5 text-xs text-slate-800">
            {d.warnings.map((w, i) => <li key={i} className="max-w-[80ch] whitespace-pre-wrap break-words">{warningText(w)}</li>)}
          </ul>
        </div>
      ) : null}
      <div className="grid gap-4 sm:grid-cols-3">
        <Pairs title="Counts" data={d.counts} />
        <Pairs title="Durations" data={d.durationsMs} format={formatDuration} />
        <Pairs title={`ACC calls${d.accCalls != null ? ` (${d.accCalls})` : ""}`} data={d.acc} />
      </div>
    </div>
  );
}

function RunRow({ api, run, open, onToggle }) {
  const status = syncRunStatus(run);
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <>
      <tr className="border-t border-slate-100">
        <th scope="row" className="sticky left-0 whitespace-nowrap bg-white px-4 py-2 font-medium text-slate-800"><When at={run.startedAt} /></th>
        <td className="whitespace-nowrap px-4 py-2 text-slate-700">{run.projectName || "Unnamed project"}</td>
        <td className="whitespace-nowrap px-4 py-2 text-slate-700">{KINDS[run.kind] ?? "Other"}</td>
        <td className="whitespace-nowrap px-4 py-2 text-slate-700">{TRIGGERS[run.trigger] ?? "Other"}</td>
        <td className={cn("whitespace-nowrap px-4 py-2 font-medium", STATUS_TONE[status] ?? "text-slate-700")}>{status}</td>
        <td className="whitespace-nowrap px-4 py-2 text-right text-slate-700">{formatDuration(run.durationMs)}</td>
        <td className="whitespace-nowrap px-4 py-2 text-right text-slate-700">{run.changed ?? "–"}</td>
        <td className="whitespace-nowrap px-4 py-2 text-right text-slate-700">{run.warningCount || "–"}</td>
        <td className="px-2 py-1">
          <Button variant="ghost" size="sm" aria-expanded={open} onClick={onToggle} aria-label={`${open ? "Hide" : "Show"} details of the sync ${relativeAge(run.startedAt)}`}>
            <Icon aria-hidden="true" />
            Details
          </Button>
        </td>
      </tr>
      {open ? (
        <tr className="bg-slate-50/60">
          <td colSpan={9} className="px-4 py-3"><RunDetail api={api} id={run.id} /></td>
        </tr>
      ) : null}
    </>
  );
}

/** Recent sync runs (newest first, filter by project and kind, "Load more" by keyset). */
function RunList({ api, projects, refreshKey }) {
  const [project, setProject] = useState("");
  const [kind, setKind] = useState("");
  const [state, setState] = useState({ runs: null, next: null, error: null, moreError: null, loadingMore: false });
  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState(null);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchSyncRuns(api, { project: project || null, kind: kind || null }, { signal: ctrl.signal })
      .then((d) => setState({ runs: d?.runs || [], next: d?.next ?? null, error: null, moreError: null, loadingMore: false }))
      .catch((e) => { if (!isAbortError(e)) setState((s) => ({ ...s, runs: null, error: e })); });
    return () => ctrl.abort();
  }, [api, project, kind, attempt, refreshKey]);

  const loadMore = useCallback(() => {
    setState((s) => ({ ...s, loadingMore: true, moreError: null }));
    fetchSyncRuns(api, { project: project || null, kind: kind || null, before: state.next })
      .then((d) => setState((s) => ({ ...s, runs: [...(s.runs || []), ...(d?.runs || [])], next: d?.next ?? null, loadingMore: false })))
      .catch((e) => setState((s) => ({ ...s, loadingMore: false, moreError: e })));
  }, [api, project, kind, state.next]);

  const filters = (
    <div className="flex flex-wrap items-center gap-3">
      <label className="flex items-center gap-2 text-xs text-slate-600">
        Project
        <select className={selectClass} value={project} onChange={(e) => { setOpen(null); setProject(e.target.value); }}>
          <option value="">All projects</option>
          {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
        </select>
      </label>
      <label className="flex items-center gap-2 text-xs text-slate-600">
        Kind
        <select className={selectClass} value={kind} onChange={(e) => { setOpen(null); setKind(e.target.value); }}>
          <option value="">All kinds</option>
          <option value="incremental">Incremental</option>
          <option value="full">Full</option>
        </select>
      </label>
    </div>
  );

  let body;
  if (state.error) {
    body = <ErrorLine className="m-4" message={describeAdminError(state.error, "the recent syncs")} onRetry={() => { setState((s) => ({ ...s, error: null })); setAttempt((n) => n + 1); }} />;
  } else if (!state.runs) {
    body = <div className="px-4"><Loading label="Loading the recent syncs…" /></div>;
  } else if (!state.runs.length) {
    body = <p className="px-4 py-4 text-sm text-slate-600">No syncs recorded yet.</p>;
  } else {
    body = (
      <>
        <div className="overflow-x-auto">
          <table className="w-full min-w-max text-left text-sm tabular-nums">
            <caption className="sr-only">Recent syncs</caption>
            <thead className="bg-slate-50 text-xs text-slate-600">
              <tr>
                <th scope="col" className={cn(thClass, "sticky left-0 bg-slate-50")}>Started</th>
                <th scope="col" className={thClass}>Project</th>
                <th scope="col" className={thClass}>Kind</th>
                <th scope="col" className={thClass}>Started by</th>
                <th scope="col" className={thClass}>Result</th>
                <th scope="col" className={cn(thClass, "text-right")}>Took</th>
                <th scope="col" className={cn(thClass, "text-right")}>Changed</th>
                <th scope="col" className={cn(thClass, "text-right")}>Warnings</th>
                <th scope="col" className={thClass}><span className="sr-only">Details</span></th>
              </tr>
            </thead>
            <tbody>
              {state.runs.map((r) => (
                <RunRow key={r.id} api={api} run={r} open={open === r.id} onToggle={() => setOpen(open === r.id ? null : r.id)} />
              ))}
            </tbody>
          </table>
        </div>
        <div className="flex flex-wrap items-center gap-3 border-t border-nya-rule px-4 py-3">
          {state.moreError ? (
            <ErrorLine className="w-full" message={describeAdminError(state.moreError, "more syncs")} onRetry={loadMore} />
          ) : state.next != null ? (
            <Button variant="outline" size="sm" onClick={loadMore} disabled={state.loadingMore} aria-label="Load more syncs">
              {state.loadingMore ? "Loading…" : "Load more"}
            </Button>
          ) : (
            <p className="text-xs text-slate-600">No more syncs.</p>
          )}
        </div>
      </>
    );
  }
  return (
    <Section title="Recent syncs" note="Every project's sync runs, newest first" actions={filters}>
      {body}
    </Section>
  );
}

/** One full sync's cell: the RFIs it changed (marked over 100), or "No full sync" (never 0). */
function DayCell({ cell }) {
  if (!cell) return <td className="whitespace-nowrap px-4 py-2 text-right text-xs text-slate-500">No full sync</td>;
  const high = cell.changed != null && cell.changed > CHANGED_MARK;
  return (
    <td className="whitespace-nowrap px-4 py-2 text-right">
      <span className={cn("tabular-nums", high ? "font-semibold text-amber-900" : "text-slate-800")}>{cell.changed ?? "–"}</span>
      {high ? <span className="ml-2 rounded border border-amber-200 bg-amber-50 px-1.5 py-0.5 text-xs text-amber-900">over {CHANGED_MARK}</span> : null}
      {cell.errors ? <span className="ml-2 text-xs text-red-800">{cell.errors} failed</span> : null}
    </td>
  );
}

/** The 14-day full-sync summary: RFIs changed per Pacific day and project. */
function FullSyncDays({ summary, error, onRetry }) {
  let body;
  if (error) body = <ErrorLine className="m-4" message={describeAdminError(error, "the sync summary")} onRetry={onRetry} />;
  else if (!summary) body = <div className="px-4"><Loading label="Loading the sync summary…" /></div>;
  else {
    const { projects, days } = fullSyncDays(summary);
    body = !projects.length ? <p className="px-4 py-4 text-sm text-slate-600">No syncs in these days.</p> : (
      <div className="overflow-x-auto">
        <table className="w-full min-w-max text-left text-sm tabular-nums">
          <caption className="sr-only">Full syncs per day</caption>
          <thead className="bg-slate-50 text-xs text-slate-600">
            <tr>
              <th scope="col" className={cn(thClass, "sticky left-0 bg-slate-50")}>Day (PT)</th>
              {projects.map((p) => <th key={p.id} scope="col" className={cn(thClass, "text-right")}>{p.name}</th>)}
            </tr>
          </thead>
          <tbody>
            {days.map((d) => (
              <tr key={d.day} className="border-t border-slate-100">
                <th scope="row" className="sticky left-0 whitespace-nowrap bg-white px-4 py-2 font-medium text-slate-800">{dayText(d.day)}</th>
                {projects.map((p) => <DayCell key={p.id} cell={d.cells[p.id]} />)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  return (
    <Section title="Full syncs, last 14 days" note={`RFIs each nightly full sync changed; over ${CHANGED_MARK} is marked`}>
      {body}
    </Section>
  );
}

/** Server tab: recent sync runs and the 14-day full-sync summary (read on open and on Refresh). */
export default function RecentSyncs({ api, refreshKey }) {
  const [summary, setSummary] = useState({ data: null, error: null });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const ctrl = new AbortController();
    fetchSyncSummary(api, { signal: ctrl.signal })
      .then((data) => setSummary({ data, error: null }))
      .catch((e) => { if (!isAbortError(e)) setSummary({ data: null, error: e }); });
    return () => ctrl.abort();
  }, [api, attempt, refreshKey]);
  const projects = fullSyncDays(summary.data).projects;
  return (
    <>
      <RunList api={api} projects={projects} refreshKey={refreshKey} />
      <FullSyncDays summary={summary.data} error={summary.error} onRetry={() => { setSummary({ data: null, error: null }); setAttempt((n) => n + 1); }} />
    </>
  );
}
