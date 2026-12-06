import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isAbortError } from "@/lib/api";
import {
  KIND_SYNC_NAMES, OVERVIEW_POLL_MS, coverageText, describeAcc, describeAdminError, describeHealth, describeKindSync,
  fetchCoverage, fetchOverview, healthSummary, ptText, sortProblemsFirst,
} from "@/lib/admin";
import { PROJECT_STATUSES } from "@/lib/setup";
import { ErrorLine, HealthBadge, Loading } from "./parts";
import ProjectStatusSheet from "./ProjectStatusSheet";

const statusLabel = (s) => PROJECT_STATUSES.find((x) => x.value === s)?.label ?? "Unknown";

function useWide(query = "(min-width: 768px)") {
  const get = () => (typeof window !== "undefined" && window.matchMedia ? window.matchMedia(query).matches : true);
  const [wide, setWide] = useState(get);
  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const mq = window.matchMedia(query);
    const on = () => setWide(mq.matches);
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, [query]);
  return wide;
}

function lastSync(row) {
  if (row.running) return "Syncing now";
  const inc = ptText(row.lastIncrementalSuccessAt);
  const full = ptText(row.lastFullSuccessAt);
  if (!inc && !full) return "Never synced";
  return inc || `Full sync ${full}`;
}

const KIND_TONE = { sky: "text-sky-800", amber: "text-amber-800", red: "text-red-700", slate: "text-slate-600" };

/** One line per other document kind of the row ("Submittals: Synced …"); nothing for RFIs only. */
function KindLines({ row, everySeconds, className = "" }) {
  const kinds = Object.entries(row.kinds || {});
  if (!kinds.length) return null;
  return kinds.map(([kind, info]) => {
    const d = describeKindSync(info, { everySeconds });
    return (
      <span key={kind} className={`block text-xs ${KIND_TONE[d.tone] ?? KIND_TONE.slate} ${className}`}>
        {`${KIND_SYNC_NAMES[kind] ?? "Other items"}: ${d.label}`}
      </span>
    );
  });
}

/**
 * Projects tab: every project's sync health, problems first. Admins: ACC account, coverage
 * (on demand), a side sheet with actions; Principals: name, status and one health badge with
 * its "as of" time (read-only). Re-read every 60 s while the page is visible.
 */
export default function ProjectsHealth({ api, admin, toast, onOpenSetup }) {
  const [overview, setOverview] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [coverage, setCoverage] = useState({ state: "idle", data: null });
  const [openId, setOpenId] = useState(null);
  const wide = useWide();
  const ctrlRef = useRef(null);

  const load = useCallback(() => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    fetchOverview(api, { signal: ctrl.signal })
      .then((data) => { setOverview(data); setError(null); })
      .catch((e) => { if (!isAbortError(e)) setError(e); });
  }, [api]);

  useEffect(() => {
    load();
    let timer = null;
    const start = () => { if (!timer) timer = setInterval(load, OVERVIEW_POLL_MS); };
    const stop = () => { clearInterval(timer); timer = null; };
    const onVisibility = () => {
      if (document.hidden) stop();
      else { load(); start(); }
    };
    if (!document.hidden) start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
      ctrlRef.current?.abort();
    };
  }, [load, attempt]);

  const showCoverage = useCallback(() => {
    setCoverage({ state: "loading", data: null });
    fetchCoverage(api)
      .then((data) => setCoverage({ state: "ready", data: data?.projects || {} }))
      .catch((e) => setCoverage({ state: "error", data: null, error: e }));
  }, [api]);

  const rows = useMemo(() => sortProblemsFirst(overview?.projects || []), [overview]);
  const every = overview?.scheduler?.every ?? null;
  const startHour = overview?.scheduler?.incrementalHours?.[0] ?? 6;
  const opts = { everySeconds: every, startHour };
  const open = rows.find((r) => r.id === openId) || null;

  if (error && !overview) {
    return <ErrorLine message={describeAdminError(error, "the projects")} onRetry={() => setAttempt((n) => n + 1)} />;
  }
  if (!overview) return <Loading label="Loading the projects…" />;

  const coverageCell = (row) => {
    if (coverage.state === "ready") return coverageText(coverage.data[row.id]);
    if (coverage.state === "error") return "Couldn't read";
    if (coverage.state === "loading") return "Loading…";
    return (
      <Button variant="link" size="sm" className="h-auto p-0 text-sky-800" onClick={showCoverage}>
        Show coverage
      </Button>
    );
  };

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-sm font-medium text-slate-800" data-testid="health-summary">
          {healthSummary(rows)}
          <span className="ml-2 font-normal text-slate-500">as of {ptText(overview.now)}</span>
        </p>
        <div className="flex items-center gap-2">
          {admin ? (
            <Button variant="outline" size="sm" onClick={showCoverage} disabled={coverage.state === "loading"}>
              {coverage.state === "ready" ? "Re-read coverage" : "Show coverage"}
            </Button>
          ) : null}
          <Button variant="ghost" size="sm" onClick={load}>
            <RefreshCw aria-hidden="true" />
            Refresh
          </Button>
        </div>
      </div>
      {error ? <ErrorLine message={`${describeAdminError(error, "the projects")} Showing the last answer.`} onRetry={load} /> : null}
      {coverage.state === "error" ? (
        <ErrorLine message={describeAdminError(coverage.error, "the coverage counts")} onRetry={showCoverage} />
      ) : null}

      {rows.length === 0 ? (
        <p className="border border-nya-rule bg-white px-6 py-8 text-sm text-slate-600">No projects yet.</p>
      ) : wide ? (
        <div className="overflow-x-auto border border-nya-rule bg-white">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Projects, problems first</caption>
            <thead className="bg-slate-50 text-xs text-slate-600">
              <tr>
                <th scope="col" className="px-4 py-2 font-medium">Project</th>
                <th scope="col" className="px-4 py-2 font-medium">Status</th>
                {admin ? <th scope="col" className="px-4 py-2 font-medium">ACC</th> : null}
                <th scope="col" className="px-4 py-2 font-medium">Last sync</th>
                <th scope="col" className="px-4 py-2 font-medium">Health</th>
                {admin ? <th scope="col" className="px-4 py-2 font-medium">Coverage</th> : null}
                {admin ? <th scope="col" className="px-4 py-2"><span className="sr-only">Details</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const h = describeHealth(row, opts);
                return (
                  <tr key={row.id} className="border-t border-slate-100 align-top">
                    <th scope="row" className="px-4 py-3 font-medium text-slate-900">{row.name || "Untitled project"}</th>
                    <td className="px-4 py-3 text-slate-700">{statusLabel(row.status)}</td>
                    {admin ? (
                      <td className="px-4 py-3 text-slate-700" title={row.account?.email || undefined}>{describeAcc(row, { admin })}</td>
                    ) : null}
                    <td className="px-4 py-3 tabular-nums text-slate-700">
                      {lastSync(row)}
                      {admin ? <KindLines row={row} everySeconds={every} className="mt-1" /> : null}
                    </td>
                    <td className="px-4 py-3">
                      <HealthBadge health={h} title={h.detail} />
                      {admin && onOpenSetup && row.health?.state === "disconnected" ? (
                        <Button variant="link" size="sm" className="mt-1 block h-auto p-0 text-xs text-sky-800" onClick={() => onOpenSetup(row.id)}>
                          Reconnect on the setup page
                        </Button>
                      ) : null}
                    </td>
                    {admin ? <td className="px-4 py-3 text-xs text-slate-700">{coverageCell(row)}</td> : null}
                    {admin ? (
                      <td className="px-4 py-3 text-right">
                        <Button variant="ghost" size="sm" onClick={() => setOpenId(row.id)} aria-label={`Details for ${row.name || "Untitled project"}`}>
                          Details
                          <ChevronRight aria-hidden="true" />
                        </Button>
                      </td>
                    ) : null}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <ul className="flex flex-col gap-2" aria-label="Projects, problems first">
          {rows.map((row) => {
            const h = describeHealth(row, opts);
            return (
              <li key={row.id} data-testid="project-card" className="border border-nya-rule bg-white px-4 py-3">
                <div className="flex items-start justify-between gap-3">
                  <p className="font-medium text-slate-900">{row.name || "Untitled project"}</p>
                  <span className="text-xs text-slate-600">{statusLabel(row.status)}</span>
                </div>
                <div className="mt-2"><HealthBadge health={h} /></div>
                <p className="mt-2 text-xs text-slate-600">
                  {admin ? `${describeAcc(row, { admin })} · ` : ""}{lastSync(row)}
                </p>
                {admin ? <KindLines row={row} everySeconds={every} className="mt-1" /> : null}
                {admin ? (
                  <div className="mt-2 flex items-center justify-between gap-2 text-xs text-slate-700">
                    <span>{coverageCell(row)}</span>
                    <Button variant="outline" size="sm" onClick={() => setOpenId(row.id)} aria-label={`Details for ${row.name || "Untitled project"}`}>
                      Details
                    </Button>
                  </div>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {admin ? (
        <ProjectStatusSheet
          api={api}
          project={open}
          onClose={() => setOpenId(null)}
          onChanged={load}
          toast={toast}
          everySeconds={every}
        />
      ) : null}
    </div>
  );
}
