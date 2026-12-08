import React, { useCallback, useEffect, useId, useState } from "react";
import { Flame, PlayCircle, RefreshCw, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { isAbortError } from "@/lib/api";
import {
  KIND_SYNC_NAMES, clearBackoff, describeAdminError, describeBackoff, describeClear, describeHealth,
  describeSyncStart, describeWarm, epochText, fetchProjectStatus, ptText, startSync, warmViews,
} from "@/lib/admin";
import { describeSyncError } from "@/lib/setup";
import { ConfirmDialog, ErrorLine, HealthBadge, Loading } from "./parts";
import { CoverageList } from "./coverage";

const MODE = { incremental: "Incremental", full: "Full" };
const RUN_STATUS = { success: "Finished", ok: "Finished", error: "Failed", skipped: "Skipped" };

function Row({ label, children }) {
  return (
    <div className="grid grid-cols-[10rem_1fr] gap-3 py-1.5 text-sm">
      <dt className="text-slate-600">{label}</dt>
      <dd className="min-w-0 text-slate-900">{children || "–"}</dd>
    </div>
  );
}

function Block({ title, children }) {
  return (
    <section className="border-t border-nya-rule px-6 py-4">
      <h3 className="mb-1 text-sm font-semibold text-slate-900">{title}</h3>
      <dl>{children}</dl>
    </section>
  );
}

function ErrorRow({ raw }) {
  if (!raw) return null;
  return (
    <Row label="Last error">
      {describeSyncError(raw)}
      <details className="mt-1 text-xs text-slate-600">
        <summary className="cursor-pointer">Technical detail</summary>
        <pre className="mt-1 whitespace-pre-wrap break-words font-mono">{raw}</pre>
      </details>
    </Row>
  );
}

/** "Running, started …" / "Done …" / the last pass's outcome / "Not started yet". */
function firstReadText(coord, health) {
  if (coord?.firstReadRunning) {
    const since = ptText(coord.firstRead?.startedAt);
    return since ? `Running, started ${since}` : "Running";
  }
  if (health?.detailCompleteAt) return `Done ${ptText(health.detailCompleteAt)}`;
  const last = coord?.firstRead;
  if (last?.finishedAt) {
    const left = Number(last.pending || 0);
    return `Last pass ${ptText(last.finishedAt)}${left ? ` · ${left} still to read` : ""}`;
  }
  return "Not started yet";
}

/**
 * Another document kind's sync (submittals): state, back-off, last result and first read,
 * with its own Clear back-off (the RFI one never touches it).
 */
function KindSyncBlock({ kind, info, everySeconds, onClear, busy }) {
  const headingId = useId();
  const name = KIND_SYNC_NAMES[kind] ?? "Other items";
  const health = info?.health || {};
  const sched = info?.scheduler;
  const coord = info?.coordinator || {};
  const last = coord.last;
  const failures = Number(sched?.failures || 0);
  return (
    <section aria-labelledby={headingId} className="border-t border-nya-rule px-6 py-4">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="text-sm font-semibold text-slate-900">{name}</h3>
        <Button size="sm" variant="outline" onClick={onClear} disabled={!!busy}>
          <RotateCcw aria-hidden="true" />
          {`Clear ${name.toLowerCase()} back-off…`}
        </Button>
      </div>
      <dl>
        <Row label="Last incremental">{ptText(health.lastIncrementalSuccessAt)}</Row>
        <Row label="Last full sync">{ptText(health.lastFullSuccessAt)}</Row>
        <Row label="Running now">
          {coord.running ? `${MODE[coord.mode] ?? "Sync"}, since ${ptText(coord.since)}` : "No"}
        </Row>
        <Row label="First read">{firstReadText(coord, health)}</Row>
        {last ? (
          <Row label="Last run here">
            {`${MODE[last.mode] ?? "Sync"}: ${RUN_STATUS[last.status] ?? "Ended"}${last.finishedAt ? `, ${ptText(last.finishedAt)}` : ""}${last.changed != null ? ` · ${last.changed} changed` : ""}`}
          </Row>
        ) : null}
        <Row label="Back-off">
          {failures > 0 ? describeBackoff(failures, sched?.skipTicks, everySeconds) : "Not paused"}
        </Row>
        {sched?.clearRequested ? <Row label="Clear">Requested; applies at the next tick</Row> : null}
        <ErrorRow raw={health.lastError} />
      </dl>
    </section>
  );
}

const ACTIONS = {
  incremental: {
    title: "Sync this project now?", action: "Sync now",
    body: "Reads the RFIs changed in ACC since the last sync. Usually takes under a minute.",
  },
  full: {
    title: "Run a full sync?", action: "Start full sync",
    body: "Re-reads every RFI from ACC; can take a while.",
  },
  clear: {
    title: "Clear the back-off?", action: "Clear back-off",
    body: "The scheduler stops waiting and tries this project again at its next tick. Fix the cause first, or it pauses again.",
  },
  clearSubmittal: {
    title: "Clear the submittals back-off?", action: "Clear submittals back-off",
    body: "The scheduler stops waiting and tries this project's submittal sync again at its next tick. The RFI sync is not affected.",
  },
  warm: {
    title: "Warm the views now?", action: "Warm views",
    body: "Builds the project's most used view groups in the background, so the next person opens them quickly.",
  },
};

/**
 * Admin side sheet for one project: its sync state, scheduler, warm-up and coverage, and the
 * four safe actions (each confirmed). `onChanged` re-reads the overview after an action.
 */
export default function ProjectStatusSheet({ api, project, onClose, onChanged, toast, everySeconds }) {
  const [state, setState] = useState({ data: null, error: null });
  const [attempt, setAttempt] = useState(0);
  const [confirm, setConfirm] = useState(null);
  const [busy, setBusy] = useState(null);
  const pid = project?.id;

  // a new request resets during render (not in the effect); no project keeps the last state
  const [stateFor, setStateFor] = useState([api, pid, attempt]);
  if (stateFor[0] !== api || stateFor[1] !== pid || stateFor[2] !== attempt) {
    setStateFor([api, pid, attempt]);
    if (pid) setState({ data: null, error: null });
  }
  useEffect(() => {
    if (!pid) return undefined;
    const ctrl = new AbortController();
    fetchProjectStatus(api, pid, { signal: ctrl.signal })
      .then((data) => setState({ data, error: null }))
      .catch((e) => { if (!isAbortError(e)) setState({ data: null, error: e }); });
    return () => ctrl.abort();
  }, [api, pid, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);

  const run = useCallback(async (kind) => {
    setBusy(kind);
    try {
      if (kind === "incremental" || kind === "full") {
        toast(describeSyncStart(await startSync(api, pid, kind), kind), "success");
      } else if (kind === "clear") {
        toast(describeClear(await clearBackoff(api, pid)), "success");
      } else if (kind === "clearSubmittal") {
        toast(describeClear(await clearBackoff(api, pid, "submittal")), "success");
      } else {
        const res = await warmViews(api, pid);
        toast(describeWarm(res), res?.kicked ? "success" : "info");
      }
    } catch (e) {
      toast(describeAdminError(e, "the project"), "error");
    } finally {
      setBusy(null);
      reload();
      onChanged?.();
    }
  }, [api, pid, toast, reload, onChanged]);

  const ask = (kind) => setConfirm({ ...ACTIONS[kind], run: () => run(kind) });

  const data = state.data;
  const running = !!(project?.running || data?.coordinator?.running || data?.health?.running);
  const health = describeHealth(project || {}, { everySeconds });
  const last = data?.coordinator?.last;
  const sched = data?.scheduler;
  const warm = data?.prewarm;
  const rawError = data?.health?.lastError || project?.lastError;

  return (
    <Sheet open={!!project} onOpenChange={(open) => (open ? null : onClose())}>
      <SheetContent className="w-full overflow-y-auto p-0 sm:max-w-xl">
        <SheetHeader className="px-6 pb-4 pt-6">
          <SheetTitle className="text-lg">{project?.name || "Untitled project"}</SheetTitle>
          <SheetDescription className="flex flex-col items-start gap-2">
            <HealthBadge health={health} />
            {health.detail ? <span className="text-pretty text-slate-600">{health.detail}</span> : null}
          </SheetDescription>
        </SheetHeader>

        <div className="flex flex-wrap gap-2 px-6 pb-4">
          <Button size="sm" onClick={() => ask("incremental")} disabled={running || !!busy}>
            <RefreshCw aria-hidden="true" />
            {running ? "Syncing…" : "Sync now"}
          </Button>
          <Button size="sm" variant="outline" onClick={() => ask("full")} disabled={running || !!busy}>
            <PlayCircle aria-hidden="true" />
            Full sync…
          </Button>
          <Button size="sm" variant="outline" onClick={() => ask("clear")} disabled={!!busy}>
            <RotateCcw aria-hidden="true" />
            Clear back-off…
          </Button>
          <Button size="sm" variant="outline" onClick={() => ask("warm")} disabled={!!busy}>
            <Flame aria-hidden="true" />
            Warm views now…
          </Button>
        </div>

        {state.error ? (
          <div className="px-6 pb-6">
            <ErrorLine message={describeAdminError(state.error, "this project's status")} onRetry={reload} />
          </div>
        ) : !data ? (
          <div className="px-6"><Loading label="Loading the project's status…" /></div>
        ) : (
          <>
            <Block title="Sync">
              <Row label="Last incremental">{ptText(data.health?.lastIncrementalSuccessAt)}</Row>
              <Row label="Last full sync">{ptText(data.health?.lastFullSuccessAt)}</Row>
              <Row label="Running now">
                {data.coordinator?.running
                  ? `${MODE[data.coordinator.mode] ?? "Sync"}, since ${ptText(data.coordinator.since)}`
                  : "No"}
              </Row>
              {last ? (
                <Row label="Last run here">
                  {`${MODE[last.mode] ?? "Sync"}: ${RUN_STATUS[last.status] ?? "Ended"}${last.finishedAt ? `, ${ptText(last.finishedAt)}` : ""}${last.changed != null ? ` · ${last.changed} changed` : ""}`}
                </Row>
              ) : null}
              <ErrorRow raw={rawError} />
            </Block>
            <Block title="Scheduler">
              {sched?.error ? (
                <Row label="State">Couldn't read</Row>
              ) : sched ? (
                <>
                  <Row label="Failed in a row">{String(sched.failures ?? 0)}</Row>
                  <Row label="Ticks to skip">{String(sched.skipTicks ?? 0)}</Row>
                  {sched.clearRequested ? <Row label="Back-off">Clear requested; applies at the next tick</Row> : null}
                </>
              ) : (
                <Row label="State">Not scheduled on this server yet</Row>
              )}
            </Block>
            {data.kinds?.submittal ? (
              <KindSyncBlock
                kind="submittal"
                info={data.kinds.submittal}
                everySeconds={everySeconds}
                busy={busy}
                onClear={() => ask("clearSubmittal")}
              />
            ) : null}
            <Block title="View warm-up">
              {warm?.error ? (
                <Row label="State">Couldn't read</Row>
              ) : warm?.enabled === false ? (
                <Row label="State">Off on this server</Row>
              ) : warm ? (
                <>
                  <Row label="Last pass">{epochText(warm.at)}</Row>
                  <Row label="Built">{`${warm.built ?? 0} of ${warm.total ?? 0}${warm.ms != null ? ` in ${Math.round(warm.ms)} ms` : ""}`}</Row>
                  <Row label="Failures">{warm.failures ? `${warm.failures}, last ${epochText(warm.lastFailureAt)}` : "None"}</Row>
                </>
              ) : (
                <Row label="State">No pass since the server started</Row>
              )}
            </Block>
            <Block title="Coverage">
              <CoverageList coverage={data.coverage} />
            </Block>
          </>
        )}
        <ConfirmDialog confirm={confirm} onClose={() => setConfirm(null)} />
      </SheetContent>
    </Sheet>
  );
}
