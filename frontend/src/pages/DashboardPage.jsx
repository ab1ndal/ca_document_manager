import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, Download, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import ProjectSwitcher from "@/components/ProjectSwitcher";
import { AppTitle } from "@/components/BrandMark";
import NoticeLine from "@/components/NoticeLine";
import KpiTiles from "@/components/dashboard/KpiTiles";
import SeriesLines from "@/components/dashboard/SeriesLines";
import AgingBars from "@/components/dashboard/AgingBars";
import AssigneeTable from "@/components/dashboard/AssigneeTable";
import DataQuality from "@/components/dashboard/DataQuality";
import EngineerTable from "@/components/dashboard/EngineerTable";
import InternalColumnDialog from "@/components/columns/InternalColumnDialog";
import RfiListSheet from "@/components/dashboard/RfiListSheet";
import { ApiError, NotFoundError, auditExport, createInternalColumn, unavailableText } from "@/lib/api";
import { formatFileStamp } from "@/lib/dates";
import { BACK_TO_LOG, RFI } from "@/lib/itemKinds";
import { enabledKinds } from "@/lib/kindLocation";
import { downloadXlsx } from "@/lib/download";
import { loadExcel } from "@/lib/loadExcel";
import { isDisconnectedWarning } from "@/lib/notices";
import { can } from "@/lib/projects";
import {
  caveat,
  ENGINEER_NONE,
  ENGINEER_PROMPT,
  PROJECT_SCOPE_NAME,
  RFIS_OFF_TEXT,
  SCOPE_GONE_NOTICE,
  WAITING_CAVEAT,
  WEEK_CHOICES,
  buildDashboardSheets,
  buildDashboardWorkbook,
  dashboardFileName,
  dashboardUrl,
  dataAsOfText,
  readDashboardParams,
  weeksWords,
  writeDashboardParams,
  dataQualityRows,
  personGoneNotice,
} from "@/lib/dashboard";

const PREPARING_AFTER_MS = 2000;
const VIEWS_TIMEOUT_MS = 8000;
const ALL = "__all__";
const DISCONNECTED_TEXT = "ACC is disconnected, so responses can't be counted. Ask an admin to reconnect.";
// only when the project's detail says so (the list entry carries no kinds)
const rfisOff = (project) => Array.isArray(project?.itemKinds) && !enabledKinds(project).includes(RFI);
const errorText = (err) => (err?.status === 503 ? unavailableText(err) : "Couldn't load the dashboard.");

function Skeleton() {
  return (
    <div aria-hidden="true" className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {Array.from({ length: 8 }, (_, i) => (
          <div key={i} className="h-28 animate-pulse rounded-xl bg-slate-100 motion-reduce:animate-none" />
        ))}
      </div>
      <div className="h-72 animate-pulse rounded-xl bg-slate-100 motion-reduce:animate-none" />
    </div>
  );
}

/** The page header: app title, project switcher, back to the table, sign out. */
function DashboardHeader({ me, project, projects, onSelectProject, onShowProjects, onNewProject, onOpenAdmin, onBack, onLogout }) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white/80 px-6 py-4 shadow-sm backdrop-blur">
      <div className="flex min-w-0 items-center gap-3">
        <AppTitle />
        <span className="h-6 w-px shrink-0 bg-slate-200" aria-hidden="true" />
        <ProjectSwitcher
          projects={projects}
          projectId={project.id}
          onChange={onSelectProject}
          onShowAll={onShowProjects}
          onNewProject={onNewProject}
          isAdmin={!!me?.isAdmin}
          onOpenAdmin={onOpenAdmin}
        />
      </div>
      <div className="flex flex-wrap items-center justify-end gap-3">
        <Button variant="outline" onClick={onBack}>
          <ArrowLeft aria-hidden="true" />
          {BACK_TO_LOG}
        </Button>
        {me?.name ? <span className="hidden text-sm text-slate-500 md:inline">{me.name}</span> : null}
        <Button variant="outline" onClick={onLogout} className="shadow-sm">
          Sign out
        </Button>
      </div>
    </header>
  );
}

/**
 * The dashboard counts RFIs only: with RFIs turned off for the project (its detail says so),
 * the page says it in words and leads back to the table; nothing is asked of the server.
 */
function RfisOff(props) {
  const { project, onBack } = props;
  return (
    <div className="min-h-screen bg-nya-ground px-4 py-4 sm:px-6">
      <div className="mx-auto flex max-w-7xl flex-col gap-4">
        <DashboardHeader {...props} />
        <main className="flex flex-col gap-4">
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Response dashboard</h1>
            <p className="text-sm text-slate-600">{project.name}</p>
          </div>
          <div role="status" className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
            <p>{RFIS_OFF_TEXT}</p>
            <button type="button" onClick={onBack} className="mt-2 rounded-sm font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600">
              {BACK_TO_LOG}
            </button>
          </div>
        </main>
      </div>
    </div>
  );
}

/**
 * Response dashboard (`?page=dashboard&scope=<view>&weeks=<n>`): how fast NYA answers and what
 * is waiting with NYA now, for the project or one saved view. Reads GET /dashboard only.
 * RFIs only: a project with RFIs turned off gets a note instead.
 */
export default function DashboardPage(props) {
  return rfisOff(props.project) ? <RfisOff {...props} /> : <Dashboard {...props} />;
}

function Dashboard({
  api,
  me,
  project,
  projects,
  initialScope = null,
  onSelectProject,
  onShowProjects,
  onNewProject,
  onOpenAdmin,
  onBack,
  onLogout,
}) {
  const [params, setParams] = useState(() => {
    const p = readDashboardParams();
    return initialScope ? { ...p, scope: initialScope } : p;
  });
  const [views, setViews] = useState([]);
  const [data, setData] = useState(null);
  const [state, setState] = useState("loading"); // loading | ready | error
  const [error, setError] = useState("");
  const [preparing, setPreparing] = useState(false);
  const [scopeNotice, setScopeNotice] = useState("");
  const [personGone, setPersonGone] = useState(false);
  const [addingColumn, setAddingColumn] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [sheet, setSheet] = useState(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const live = useRef(true);
  useEffect(() => () => void (live.current = false), []);

  useEffect(() => writeDashboardParams(params), [params]);

  useEffect(() => {
    let on = true;
    api.get("/views?kind=rfi", { timeoutMs: VIEWS_TIMEOUT_MS }).then(
      (listing) => on && setViews(Array.isArray(listing?.views) ? listing.views : []),
      () => {}
    );
    return () => {
      on = false;
    };
  }, [api]);

  // a new request resets during render (not in the effect): the same states, no extra pass
  const request = [api, params.scope, params.weeks, params.person, attempt];
  const [requestFor, setRequestFor] = useState(request);
  if (request.some((v, i) => v !== requestFor[i])) {
    setRequestFor(request);
    setState("loading");
    setPreparing(false);
  }
  useEffect(() => {
    let on = true;
    const timer = setTimeout(() => on && setPreparing(true), PREPARING_AFTER_MS);
    api.get(dashboardUrl(params.scope, params.weeks, false, params.person)).then(
      (got) => {
        if (!on) return;
        setData(got);
        setState("ready");
      },
      (err) => {
        if (!on) return;
        if (err instanceof NotFoundError && params.scope) {
          setScopeNotice(SCOPE_GONE_NOTICE);
          setParams((p) => ({ ...p, scope: null }));
          return;
        }
        if (err instanceof ApiError && err.status === 400 && err.body?.error === "invalid_person_column" && params.person) {
          // archived or gone meanwhile: the default column, with a notice (never a blank page)
          setPersonGone(true);
          setParams((p) => ({ ...p, person: null }));
          return;
        }
        setError(errorText(err));
        setState("error");
      }
    );
    return () => {
      on = false;
      clearTimeout(timer);
    };
  }, [api, params.scope, params.weeks, params.person, attempt]);

  const scopeName = data?.scope?.view ? data.scope.name || "this view" : PROJECT_SCOPE_NAME;
  const open = useMemo(() => data?.open || [], [data]);
  const openSheet = useCallback(
    (kind, extra) => {
      const pick = {
        overdue: ["Overdue RFIs", (r) => r.overdue],
        dueSoon: ["Due in the next 5 business days", (r) => r.dueSoon],
        answeredWaiting: ["Answered by NYA, waiting on others", (r) => !r.awaiting, true],
        bucket: [extra === "unknown" ? "Waiting since unknown" : `Waiting ${extra} business days`, (r) => r.awaiting && (r.bucket || "unknown") === extra],
        holder: [`Held by ${extra?.label}`, (r) => (r.assignees?.length ? r.assignees : ["Unassigned"]).includes(extra?.label)],
      }[kind];
      setSheet({ title: pick[0], rows: open.filter(pick[1]), answered: !!pick[2] });
    },
    [open]
  );
  const showAll = useCallback(
    async (line) => {
      try {
        const full = await api.get(dashboardUrl(params.scope, params.weeks, true, params.person));
        const fresh = full?.dataQuality?.[line.key];
        const { rows, note } = dataQualityRows(fresh ? { ...fresh, key: line.key } : line, full?.rfis);
        setSheet({ title: line.text, rows, note });
      } catch {
        const note = line.more > 0 ? `Showing the first ${line.numbers.length} of ${line.count} RFIs.` : "";
        setSheet({ title: line.text, rows: line.numbers.map((number) => ({ number })), note });
      }
    },
    [api, params]
  );

  const doExport = async () => {
    setExporting(true);
    setExportError("");
    try {
      const full = await api.get(dashboardUrl(params.scope, params.weeks, true, params.person));
      const Excel = await loadExcel();
      const at = new Date();
      const sheets = buildDashboardSheets(full, { project: project.name, scopeName, dataAsOf: full.dataAsOf, warnings: full.warnings || [] });
      const wb = buildDashboardWorkbook(Excel, sheets, at);
      downloadXlsx(await wb.xlsx.writeBuffer(), dashboardFileName(project.name, scopeName, formatFileStamp(at)));
      auditExport(api, { kind: "dashboard", view: params.scope || "", rows: (full.rfis || []).length });
    } catch (err) {
      console.error("Dashboard export failed:", err);
      if (live.current) setExportError("Couldn't create the Excel file — please try again.");
    } finally {
      if (live.current) setExporting(false);
    }
  };

  const warnings = useMemo(() => data?.warnings || [], [data]);
  const noIdentity = !!data && data.window?.answered == null && warnings.some(isDisconnectedWarning);
  const notices = useMemo(() => {
    const out = [];
    if (scopeNotice) out.push({ key: "scope", text: scopeNotice, attention: true });
    if (personGone) out.push({ key: "person", text: personGoneNotice(data?.personColumns?.[0]?.name), attention: true });
    if (noIdentity) out.push({ key: "disc", text: DISCONNECTED_TEXT, attention: true });
    warnings.forEach((w, i) => out.push({ key: `w${i}`, text: w, attention: true }));
    return out;
  }, [scopeNotice, personGone, data, noIdentity, warnings]);
  const canManage = can(project, "manage_members") || can(project, "edit_settings");
  const canAddColumn = can(project, "edit_settings");
  const addPersonColumn = async (payload) => {
    try {
      await createInternalColumn(api, payload, { timeoutMs: 15000 });
      setAddingColumn(false);
      setAttempt((n) => n + 1);
      return null;
    } catch (err) {
      return {
        text:
          err?.body?.error === "duplicate_name"
            ? "A column with that name already exists. Pick another name."
            : "Couldn't add the column — please try again.",
      };
    }
  };
  const empty =
    !!data && !data.now?.withNyaNow && !data.window?.received && !(data.series?.points || []).some((p) => p.answered);

  const header = (
    <DashboardHeader
      me={me}
      project={project}
      projects={projects}
      onSelectProject={onSelectProject}
      onShowProjects={onShowProjects}
      onNewProject={onNewProject}
      onOpenAdmin={onOpenAdmin}
      onBack={onBack}
      onLogout={onLogout}
    />
  );

  return (
    <div className="min-h-screen bg-nya-ground px-4 py-4 sm:px-6">
      <div className="mx-auto flex max-w-7xl flex-col gap-4">
        {header}
        <main className="flex flex-col gap-4">
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="min-w-0">
              <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Response dashboard</h1>
              <p className="text-sm text-slate-600">
                {project.name} · {scopeName} · {weeksWords(params.weeks)}
                {data ? ` · ${dataAsOfText(data.dataAsOf)}` : ""}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Select
                value={params.scope || ALL}
                onValueChange={(v) => {
                  setScopeNotice("");
                  setParams((p) => ({ ...p, scope: v === ALL ? null : v }));
                }}
              >
                <SelectTrigger aria-label="Scope" className="h-9 w-auto min-w-[14rem]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={ALL}>{PROJECT_SCOPE_NAME}</SelectItem>
                  {views.map((v) => (
                    <SelectItem key={v.id} value={v.id}>
                      {v.name}
                    </SelectItem>
                  ))}
                  {params.scope && !views.some((v) => v.id === params.scope) ? (
                    <SelectItem value={params.scope}>{data?.scope?.name || "This view"}</SelectItem>
                  ) : null}
                </SelectContent>
              </Select>
              <Select value={String(params.weeks)} onValueChange={(v) => setParams((p) => ({ ...p, weeks: Number(v) }))}>
                <SelectTrigger aria-label="Period" className="h-9 w-auto min-w-[9rem]">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {WEEK_CHOICES.map((w) => (
                    <SelectItem key={w} value={String(w)}>
                      Last {w} weeks
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {can(project, "export") ? (
                <Button variant="outline" onClick={doExport} disabled={!data || exporting}>
                  <Download aria-hidden="true" />
                  {exporting ? "Exporting…" : "Export"}
                </Button>
              ) : null}
            </div>
          </div>
          {exportError ? <p role="alert" className="text-sm text-red-700">{exportError}</p> : null}
          {notices.length ? <NoticeLine notices={notices} defaultOpen={notices.length > 1} /> : null}
          <div aria-live="polite" className="sr-only">
            {state === "loading" && preparing ? "Preparing the dashboard…" : ""}
          </div>
          {state === "error" ? (
            <div role="alert" className="flex items-center gap-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800">
              {error}
              <Button size="sm" variant="outline" onClick={() => setAttempt((n) => n + 1)}>
                <RotateCw aria-hidden="true" />
                Retry
              </Button>
            </div>
          ) : null}
          {state === "loading" && preparing ? <p className="text-sm text-slate-600">Preparing the dashboard…</p> : null}
          {!data ? (
            state === "loading" ? <Skeleton /> : null
          ) : empty ? (
            <div className="rounded-xl border border-slate-200 bg-white p-6 text-sm text-slate-700">
              <p>
                No RFIs with NYA yet in {scopeName}. Numbers appear once a sync finds RFIs NYA took part in.
              </p>
              <button type="button" onClick={onBack} className="mt-2 rounded-sm font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600">
                {BACK_TO_LOG}
              </button>
            </div>
          ) : (
            <div aria-busy={state === "loading" || undefined} className={`flex flex-col gap-4 transition-opacity ${state === "loading" ? "opacity-60" : ""}`}>
              <KpiTiles data={data} scopeName={scopeName} open={openSheet} />
              {data.byEngineer?.column ? (
                <EngineerTable
                  block={data.byEngineer}
                  columns={data.personColumns || []}
                  value={params.person}
                  onPick={(id) => {
                    setPersonGone(false);
                    const first = data.personColumns?.[0]?.id;
                    setParams((p) => ({ ...p, person: id === first ? null : id }));
                  }}
                />
              ) : data.byEngineer ? (
                <p className="flex flex-wrap items-center gap-x-2 text-sm text-slate-600">
                  {canManage ? ENGINEER_PROMPT : ENGINEER_NONE}
                  {canAddColumn ? (
                    <button
                      type="button"
                      onClick={() => setAddingColumn(true)}
                      className="rounded-sm font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
                    >
                      New Person column…
                    </button>
                  ) : null}
                </p>
              ) : null}
              <div className="grid gap-4 lg:grid-cols-2">
                <SeriesLines series={data.series} weeks={data.weeks} />
                <AgingBars aging={data.now?.aging} onOpen={(b) => openSheet("bucket", b)} />
              </div>
              <AssigneeTable block={data.byAssignee} onOpenRow={(r) => openSheet("holder", r)} />
              {data.byInitials ? <AssigneeTable block={data.byInitials} kind="responses" /> : null}
              <DataQuality dataQuality={data.dataQuality} projectId={project.id} onShowAll={showAll} />
              <p className="text-xs text-slate-500">
                {caveat(data.overdueBy)} {WAITING_CAVEAT}
              </p>
            </div>
          )}
        </main>
      </div>
      <RfiListSheet list={sheet} projectId={project.id} onClose={() => setSheet(null)} overdueBy={data?.overdueBy} />
      {canAddColumn ? (
        <InternalColumnDialog
          open={addingColumn}
          onOpenChange={setAddingColumn}
          mode="create"
          initialType="person"
          view={{ name: "every view that lists it" }}
          rights={{ project: { allowed: true }, view: { allowed: false }, any: true }}
          onSubmit={addPersonColumn}
        />
      ) : null}
    </div>
  );
}
