import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isAbortError } from "@/lib/api";
import { describeAdminError, epochText, fetchServer, formatUptime, ptText } from "@/lib/admin";
import { ErrorLine, Loading, Section, StatTable } from "./parts";

const POOL_NAMES = { request: "Requests", sync: "Syncs", prewarm: "Warm-up" };
const failed = (part) => !part || part.error;
const RESULT = {
  started: "Sync started", running: "Already running", backoff: "Paused (back-off)",
  capped: "Waiting (too many syncs at once)", error: "Couldn't start", off_hours: "Outside sync hours",
};

function Stat({ label, value }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-slate-600">{label}</dt>
      <dd className="text-sm font-medium tabular-nums text-slate-900">{value ?? "–"}</dd>
    </div>
  );
}

function Unreadable() {
  return <p className="px-4 py-4 text-sm text-red-900">Couldn't read this part.</p>;
}

/**
 * Server tab: this instance's in-memory counters (reset on restart). Read on demand only:
 * a manual Refresh with the time it was read, no polling.
 */
export default function ServerStats({ api }) {
  const [state, setState] = useState({ data: null, error: null, at: null, loading: true });
  const [attempt, setAttempt] = useState(0);
  const refresh = useCallback(() => {
    setState((s) => ({ ...s, error: null, loading: true }));
    setAttempt((n) => n + 1);
  }, []);

  useEffect(() => {
    const ctrl = new AbortController();
    fetchServer(api, { signal: ctrl.signal })
      .then((data) => setState({ data, error: null, at: new Date(), loading: false }))
      .catch((e) => { if (!isAbortError(e)) setState((s) => ({ ...s, error: e, loading: false })); });
    return () => ctrl.abort();
  }, [api, attempt]);

  if (!state.data && state.error) {
    return <ErrorLine message={describeAdminError(state.error, "the server's numbers")} onRetry={refresh} />;
  }
  if (!state.data) return <Loading label="Loading the server's numbers…" />;

  const d = state.data;
  const proc = d.process || {};
  const uptime = Number(proc.uptime_s);
  const startedAt = Number.isFinite(uptime) && state.at ? new Date(state.at.getTime() - uptime * 1000) : null;
  const caches = d.caches || {};
  const groups = caches.groups || {};
  const warm = caches.prewarm || {};
  const sched = d.scheduler || {};
  const pools = Object.entries(d.pools || {});

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-sm font-medium text-slate-900">
            {startedAt ? `Since the server started at ${ptText(startedAt)}` : "Since the server started"}
          </p>
          <p className="text-xs text-pretty text-slate-600">
            These numbers live in this server's memory only: they reset when it restarts or is redeployed.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-xs text-slate-600" role="status">Updated {ptText(state.at)}</span>
          <Button variant="outline" size="sm" onClick={refresh} disabled={state.loading}>
            <RefreshCw aria-hidden="true" />
            Refresh
          </Button>
        </div>
      </div>
      {state.error ? <ErrorLine message={`${describeAdminError(state.error, "the server's numbers")} Showing the last answer.`} onRetry={refresh} /> : null}

      <Section title="This server">
        <dl className="grid grid-cols-2 gap-4 px-4 py-3 sm:grid-cols-3 lg:grid-cols-6">
          <Stat label="Version" value={d.version} />
          <Stat label="Up for" value={failed(d.process) ? "Couldn't read" : formatUptime(uptime)} />
          <Stat label="Memory" value={proc.rss_mb != null ? `${Math.round(proc.rss_mb)} MB` : "–"} />
          <Stat label="Threads" value={proc.threads} />
          <Stat label="Request threads busy" value={d.threads ? `${d.threads.busy} of ${d.threads.limit}` : "–"} />
        </dl>
        <StatTable
          caption="Database connection pools"
          columns={[
            { key: "name", label: "Pool", render: (r) => POOL_NAMES[r[0]] ?? "Other pool" },
            { key: "size", label: "Size", num: true, render: (r) => (failed(r[1]) ? "Couldn't read" : r[1].pool_size) },
            { key: "available", label: "Available", num: true, render: (r) => (failed(r[1]) ? "" : r[1].pool_available) },
            { key: "waiting", label: "Waiting", num: true, render: (r) => (failed(r[1]) ? "" : r[1].requests_waiting ?? 0) },
          ]}
          rows={pools}
          empty="No pools reported."
        />
      </Section>

      <Section title="ACC calls" note="Per project and path, since the server started">
        {failed(d.acc) ? <Unreadable /> : (
          <StatTable
            caption="ACC calls"
            columns={[
              { key: "projectName", label: "Project" },
              { key: "method", label: "Method" },
              { key: "path", label: "Path" },
              { key: "status", label: "Status", num: true },
              { key: "n", label: "Calls", num: true },
            ]}
            rows={d.acc.calls}
            empty="No ACC calls since the server started."
          />
        )}
        {!failed(d.acc) && d.acc.retries?.length ? (
          <StatTable
            caption="ACC retries"
            columns={[
              { key: "projectName", label: "Project" },
              { key: "method", label: "Method" },
              { key: "path", label: "Path (retried)" },
              { key: "n", label: "Retries", num: true },
            ]}
            rows={d.acc.retries}
          />
        ) : null}
        {!failed(d.acc) && d.acc.truncated?.length ? (
          <StatTable
            caption="ACC lists cut short"
            columns={[
              { key: "projectName", label: "Project" },
              { key: "path", label: "Path (cut short)" },
              { key: "n", label: "Times", num: true },
            ]}
            rows={d.acc.truncated}
          />
        ) : null}
      </Section>

      <Section title="View caches">
        {failed(d.caches) ? <Unreadable /> : (
          <>
            <dl className="grid grid-cols-2 gap-4 px-4 py-3 sm:grid-cols-4 lg:grid-cols-8">
              <Stat label="Cached groups" value={`${groups.size ?? 0} of ${groups.max ?? "–"}`} />
              <Stat label="Hits" value={groups.hits} />
              <Stat label="Misses" value={groups.misses} />
              <Stat label="Waited on a build" value={groups.waits} />
              <Stat label="Fallback builds" value={groups.fallbacks} />
              <Stat label="Evictions" value={groups.evictions} />
              <Stat label="Row memos" value={caches.rowMemos ? `${caches.rowMemos.size} of ${caches.rowMemos.max}` : "–"} />
              <Stat label="Row snapshots" value={caches.rowSnapshots ? `${caches.rowSnapshots.projects} of ${caches.rowSnapshots.max}` : "–"} />
            </dl>
            <StatTable
              caption="Cached groups per project"
              columns={[{ key: "projectName", label: "Project" }, { key: "groups", label: "Cached groups", num: true }]}
              rows={groups.byProject}
              empty="No groups cached."
            />
          </>
        )}
      </Section>

      <Section title="Warm-up" note={warm.enabled === false ? "Off on this server" : `${warm.remembered ?? 0} groups remembered`}>
        {failed(d.caches) ? <Unreadable /> : warm.enabled === false ? null : (
          <StatTable
            caption="Warm-up passes per project"
            columns={[
              { key: "projectName", label: "Project" },
              { key: "at", label: "Last pass", render: (r) => epochText(r.at) || "–" },
              { key: "built", label: "Built", num: true, render: (r) => `${r.built ?? 0} of ${r.total ?? 0}` },
              { key: "ms", label: "Took", num: true, render: (r) => (r.ms != null ? `${Math.round(r.ms)} ms` : "–") },
              { key: "restarted", label: "Restarted by a write", num: true },
              { key: "failures", label: "Failures", num: true },
              { key: "lastFailureAt", label: "Last failure", render: (r) => (r.lastFailureAt ? `${epochText(r.lastFailureAt)}${r.lastFailure ? ` (${r.lastFailure})` : ""}` : "–") },
            ]}
            rows={warm.passes}
            empty="No warm-up pass since the server started."
          />
        )}
      </Section>

      <Section
        title="Scheduler"
        note={failed(sched) && sched.error ? "Couldn't read" : sched.enabled ? `Every ${sched.every} s · last tick ${ptText(sched.lastTickAt) || "not yet"}` : "Off on this server"}
      >
        {sched.error ? <Unreadable /> : sched.enabled ? (
          <StatTable
            caption="Scheduler per project"
            columns={[
              { key: "projectName", label: "Project" },
              { key: "result", label: "Last tick", render: (r) => RESULT[r.result] ?? "Other" },
              { key: "failures", label: "Failed in a row", num: true },
              { key: "skipTicks", label: "Ticks to skip", num: true },
            ]}
            rows={sched.projects}
            empty="No project scheduled yet."
          />
        ) : null}
      </Section>
    </div>
  );
}
