import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardContent } from "@/components/ui/card";
import { AlertTriangle, ChevronLeft, ChevronRight, CloudOff, Eye, RefreshCw, Settings, Wrench } from "lucide-react";
import FiltersPanel from "@/components/filters/FiltersPanel";
import RFITable from "@/components/RFITable";
import ExportButton from "@/components/ExportButton";
import ConfigTab from "@/components/ConfigTab";
import ReviewPanel from "@/components/ReviewPanel";
import RFIDetailPanel from "@/components/RFIDetailPanel";
import SyncStatus from "@/components/SyncStatus";
import ProjectSwitcher from "@/components/ProjectSwitcher";
import Toaster from "@/components/Toaster";
import { Badge } from "@/components/Badges";
import { getDefaultIncrementConfig } from "@/lib/fieldDefaults";
import { loadFieldSource, readCachedFieldSource, sourceColumns } from "@/lib/fieldCatalog";
import { EMPTY_LOOKUPS, normalizeLookups, readCachedLookups, saveCachedLookups } from "@/lib/lookups";
import { formatDateTime } from "@/lib/dates";
import { activeFlagDefs, filterByFlags, flagCounts, toggleFlag } from "@/lib/flags";
import { AuthError, ForbiddenError, NotFoundError, TimeoutError } from "@/lib/api";
import { projectKey } from "@/lib/viewCache";
import { can, isProjectGoneError } from "@/lib/projects";
import { useView } from "@/hooks/useView";
import { findPlacement } from "@/lib/rfiDetail";
import { REVIEW_HEADING_ID } from "@/lib/focus";
import { DEFAULT_INCREMENT, toIncrement } from "@/lib/increments";

const CONFIG_TIMEOUT_MS = 8000;
const TOAST_MS = 6000;
const ERROR_TOAST_MS = 12000; // errors stay long enough to read and act on

const isIncrementView = (name) => /^INC \d+$/.test(name || "");

const configFor = (configs, inc) => configs?.[inc] || getDefaultIncrementConfig();

const fieldKeysOf = (cfg) =>
  (cfg.fields || [])
    .filter((f) => f.enabled)
    .slice()
    .sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    .map((f) => f.key);

// Increment configs are cached per project so the first view can load without waiting for them.
function readCachedConfigs(projectId) {
  try {
    const raw = window.localStorage.getItem(projectKey(projectId, "increments"));
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeCachedConfigs(projectId, configs) {
  try {
    window.localStorage.setItem(projectKey(projectId, "increments"), JSON.stringify(configs || {}));
  } catch {
    /* best-effort */
  }
}

function describeLoadError(err, view) {
  if (!err) return "";
  if (err instanceof TimeoutError) return `${view} is taking too long to load.`;
  if (err instanceof AuthError) return "Your sign-in has expired — please sign in again.";
  if (err instanceof ForbiddenError) return "You don't have access to this project — ask an Admin or your PM.";
  // Views are only INC 1-6, which the server always knows: a 404 means the
  // project itself is gone (archived, removed, or no longer visible to this user).
  if (err instanceof NotFoundError) return "This project is no longer available.";
  if (err.status === 0) return "Can't reach the server.";
  if (err.status === 503) return "The database is unavailable right now.";
  return `Couldn't load ${view}.`;
}

function Banner({ tone = "amber", icon = AlertTriangle, children, action }) {
  const Icon = icon;
  const tones = {
    amber: "border-amber-200 bg-amber-50 text-amber-900",
    slate: "border-slate-200 bg-slate-50 text-slate-700",
    rose: "border-rose-200 bg-rose-50 text-rose-900",
  };
  return (
    // Errors interrupt screen readers; warnings and status are announced politely.
    <div
      role={tone === "rose" ? "alert" : "status"}
      className={`flex items-center gap-3 rounded-xl border px-4 py-2 text-sm ${tones[tone]}`}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="flex-1">{children}</div>
      {action}
    </div>
  );
}

function SkeletonTable() {
  return (
    <div className="flex h-full flex-col gap-3 p-4" aria-busy="true" aria-label="Loading RFIs">
      <div className="h-6 w-1/3 animate-pulse rounded bg-slate-100" />
      {Array.from({ length: 8 }).map((_, i) => (
        <div key={i} className="flex gap-3">
          <div className="h-10 w-24 animate-pulse rounded bg-slate-100" />
          <div className="h-10 flex-1 animate-pulse rounded bg-slate-100" />
          <div className="h-10 w-1/3 animate-pulse rounded bg-slate-100" />
        </div>
      ))}
    </div>
  );
}

/**
 * One project's RFI views. `api` is scoped to the project (`api.forProject(id)`) and App keys
 * this page by project id, so switching projects starts from a clean state.
 * `project`: list entry + detail ({id, name, status, permissions, connection?, sync?}).
 */
export default function MainPage({
  api,
  me,
  project,
  projects,
  onSelectProject,
  onOpenSetup,
  onNewProject,
  onProjectGone,
  onLogout,
  initialNotice,
}) {
  const projectId = project.id;
  const isSetup = project.status === "setup";
  const allowDecide = can(project, "decide");
  const allowExport = can(project, "export");
  const allowSettings = can(project, "edit_settings");
  const allowFullSync = can(project, "connect");

  const [toasts, setToasts] = useState(() =>
    initialNotice ? [{ id: 1, message: initialNotice.message, kind: initialNotice.kind }] : []
  );
  const toastIdRef = useRef(1);
  const dismissToast = useCallback((id) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const toast = useCallback(
    (message, kind = "info") => {
      const id = ++toastIdRef.current;
      setToasts((t) => [...t.filter((x) => x.message !== message), { id, message, kind }].slice(-4));
      setTimeout(() => dismissToast(id), kind === "error" ? ERROR_TOAST_MS : TOAST_MS);
    },
    [dismissToast]
  );
  useEffect(() => {
    if (!initialNotice) return undefined;
    const timer = setTimeout(() => dismissToast(1), TOAST_MS);
    return () => clearTimeout(timer);
  }, [initialNotice, dismissToast]);

  const v = useView(api, { projectId, onToast: toast });
  const { load } = v;

  // 404/403 on a view: the project went away mid-session; App reloads the list and moves on.
  useEffect(() => {
    if (isProjectGoneError(v.error)) onProjectGone?.(projectId);
  }, [v.error, onProjectGone, projectId]);

  const [showSidebar, setShowSidebar] = useState(true);
  const [showConfig, setShowConfig] = useState(false);
  const [selectedFlags, setSelectedFlags] = useState([]); // "Flagged only" filter (flag keys)
  // RFI detail panel: the open RFI and the list it was opened from (Previous / Next order).
  // `seq` changes per open/step so the panel always fetches fresh detail.
  const [openRfi, setOpenRfi] = useState(null);
  const openSeqRef = useRef(0);
  const openDetail = useCallback((row, list) => {
    if (!row?.id) return;
    openSeqRef.current += 1;
    setOpenRfi({ id: row.id, row, list: Array.isArray(list) ? list : [row], seq: openSeqRef.current });
  }, []);
  const closeDetail = useCallback(() => setOpenRfi(null), []);
  const resultsHeadingRef = useRef(null);
  // On close, when the opener is gone (its review row moved after a decision, or the grid
  // re-rendered the cell): the grid's focused cell, else the review list, else the results.
  const detailFocusFallbacks = useCallback(
    () => [
      document.querySelector(".ag-cell-focus"),
      document.getElementById(REVIEW_HEADING_ID),
      resultsHeadingRef.current,
    ],
    []
  );
  const [allConfigs, setAllConfigs] = useState(() => readCachedConfigs(projectId) || {});
  const [filters, setFilters] = useState(() => ({
    searchText: configFor(readCachedConfigs(projectId), DEFAULT_INCREMENT).searchTerm || "",
    increment: DEFAULT_INCREMENT,
  }));

  const filtersRef = useRef(filters);
  useEffect(() => {
    filtersRef.current = filters;
  }, [filters]);

  const activeConfig = useMemo(() => configFor(allConfigs, filters.increment), [allConfigs, filters.increment]);
  // The project's field catalog: column names, formatting types (v1-imported configs carry no
  // `type`) and the ConfigTab picker. Cached copy at once, fresh copy in the background.
  const [fieldSource, setFieldSource] = useState(() => readCachedFieldSource(projectId));
  const [fieldsFailed, setFieldsFailed] = useState(false);
  const fieldsReqRef = useRef(0);
  const reloadFields = useCallback(() => {
    const req = ++fieldsReqRef.current;
    loadFieldSource(api, projectId, { timeoutMs: CONFIG_TIMEOUT_MS })
      .then((source) => {
        if (req !== fieldsReqRef.current) return;
        setFieldSource(source);
        setFieldsFailed(false);
      })
      .catch(() => {
        // the cached source (or built-ins only) still applies
        if (req === fieldsReqRef.current) setFieldsFailed(true);
      });
  }, [api, projectId]);
  useEffect(() => {
    reloadFields();
    return () => {
      fieldsReqRef.current += 1; // drop a reply that lands after unmount
    };
  }, [reloadFields]);
  // People / location names: cached copy at once, fresh copy in the background (never blocks).
  const [lookups, setLookups] = useState(() => readCachedLookups(projectId) || EMPTY_LOOKUPS);
  useEffect(() => {
    let cancelled = false;
    api
      .get("/lookups", { timeoutMs: CONFIG_TIMEOUT_MS })
      .then((res) => {
        if (cancelled || !res) return;
        const next = normalizeLookups(res);
        setLookups(next);
        saveCachedLookups(projectId, next);
      })
      .catch(() => {}); // cached names (or "Unknown user") still show
    return () => {
      cancelled = true;
    };
  }, [api, projectId]);
  const tableFields = useMemo(
    () => sourceColumns(activeConfig.fields || [], fieldSource),
    [activeConfig.fields, fieldSource]
  );

  // Load `inc` with its saved search term and columns.
  const openIncrement = useCallback(
    (name, configs) => {
      const inc = toIncrement(name); // never ask the server for a retired or unknown view
      const cfg = configFor(configs, inc);
      const q = cfg.searchTerm || "";
      setFilters({ increment: inc, searchText: q });
      load(inc, q, fieldKeysOf(cfg));
    },
    [load]
  );

  // First paint: light background, start the view at once (cached configs if any), then
  // fetch the saved configs and reload only if they differ from what we used.
  // A project still in setup has no views yet: nothing to load.
  useEffect(() => {
    document.documentElement.classList.remove("dark");
    document.documentElement.style.backgroundColor = "#f7f9fc";
    const restoreBackground = () => {
      document.documentElement.style.backgroundColor = "";
    };
    if (isSetup) return restoreBackground;

    // Filters were initialised from the same cache (useState initialiser), so only load here.
    const cached = readCachedConfigs(projectId);
    if (cached) {
      const cfg = configFor(cached, DEFAULT_INCREMENT);
      load(DEFAULT_INCREMENT, cfg.searchTerm || "", fieldKeysOf(cfg));
    }

    let cancelled = false;
    api
      .get("/config/increments", { timeoutMs: CONFIG_TIMEOUT_MS })
      .then((configs) => {
        if (cancelled) return;
        const fresh = configs || {};
        writeCachedConfigs(projectId, fresh);
        setAllConfigs(fresh);
        const inc = filtersRef.current.increment;
        if (!cached || JSON.stringify(configFor(cached, inc)) !== JSON.stringify(configFor(fresh, inc))) {
          openIncrement(inc, fresh);
        }
      })
      .catch(() => {
        if (!cancelled && !cached) openIncrement(filtersRef.current.increment, {});
      });

    return () => {
      cancelled = true;
      restoreBackground();
    };
  }, [api, projectId, isSetup, load, openIncrement]);

  const handleIncrementChange = (inc) => openIncrement(inc, allConfigs);

  const handleSearch = () => {
    load(filters.increment, filters.searchText, fieldKeysOf(activeConfig));
  };

  const handleConfigSave = (updatedConfigs) => {
    // ConfigTab passes the saved configs; apply them so the table and search term update at once.
    if (updatedConfigs) {
      setAllConfigs(updatedConfigs);
      writeCachedConfigs(projectId, updatedConfigs);
      openIncrement(filters.increment, updatedConfigs);
    }
    setShowConfig(false);
  };

  // ------------------------------------------------------------------ derived view state

  const data = v.data;
  const shownView = data?.view || v.view || filters.increment;
  const isInc = isIncrementView(shownView);
  // Accepted RFIs live in the table; list them in the review panel so a decision can be undone.
  const acceptedRows = useMemo(
    () => (isInc ? (data?.items || []).filter((r) => r.decision === "accepted") : []),
    [isInc, data]
  );
  // The open RFI's current row and bucket (it moves after Accept/Reject/Undo), increments only.
  const openPlacement = useMemo(
    () => (isInc && openRfi ? findPlacement(data, openRfi.id) : null),
    [isInc, data, openRfi]
  );
  const counts = data?.counts || {};
  const warnings = data?.warnings || [];
  const offline = v.fromCache && !!v.error;
  const canDecide = isInc && !!data && !v.fromCache;
  const newCount = (counts.new ?? 0) + (counts.updated ?? 0);
  const itemCount = counts.items ?? (data?.items || []).length;
  const reviewCount = (data?.review || []).length;
  const emptyMessage = !isInc
    ? "No RFIs match this search. Try fewer words, or OR between alternatives."
    : reviewCount
      ? "No RFIs included yet. Check Needs review below."
      : "No RFIs in this increment yet.";
  const errorText = describeLoadError(v.error, v.view || filters.increment);
  // Orange flags: chips per active rule (with counts) filter the table to flagged rows.
  const flagDefs = useMemo(() => data?.flagDefs || [], [data]);
  const activeFlags = useMemo(() => activeFlagDefs(flagDefs), [flagDefs]);
  const flagCountByKey = useMemo(() => flagCounts(data?.items, activeFlags), [data, activeFlags]);
  const shownFlags = useMemo(
    () => selectedFlags.filter((k) => activeFlags.some((d) => d.key === k)),
    [selectedFlags, activeFlags]
  );
  const tableRows = useMemo(() => filterByFlags(data?.items || [], shownFlags), [data, shownFlags]);
  const showAccBanner =
    project.connection?.connected === false && !warnings.some((w) => /disconnected/i.test(w));

  const header = (
    <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white/80 px-6 py-4 shadow-sm backdrop-blur">
      <div className="flex min-w-0 items-center gap-3">
        <h1 className="shrink-0 text-xl font-semibold tracking-tight">CA Document Manager</h1>
        <span className="h-6 w-px shrink-0 bg-slate-200" aria-hidden="true" />
        <ProjectSwitcher
          projects={projects}
          projectId={projectId}
          onChange={onSelectProject}
          onOpenSetup={onOpenSetup}
          onNewProject={onNewProject}
          isAdmin={!!me?.isAdmin}
        />
      </div>

      <div className="flex flex-wrap items-center justify-end gap-3">
        {allowSettings && !isSetup && !showConfig ? (
          <Button variant="outline" onClick={() => setShowConfig(true)}>
            <Settings className="h-4 w-4" aria-hidden="true" />
            Configure Table
          </Button>
        ) : null}
        {me?.name ? <span className="hidden text-sm text-slate-500 md:inline">{me.name}</span> : null}
        <Button variant="outline" onClick={onLogout} className="shadow-sm">
          Sign out
        </Button>
      </div>
    </header>
  );

  if (isSetup) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
        <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
          {header}
          <main className="flex min-h-[calc(100vh-8rem)] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white/60">
            <div className="flex max-w-xl flex-col items-center gap-3 px-6 text-center" role="status">
              <span className="flex h-12 w-12 items-center justify-center rounded-full border border-amber-200 bg-amber-50 text-amber-700">
                <Wrench className="h-6 w-6" aria-hidden="true" />
              </span>
              <p className="text-base font-medium text-pretty text-slate-800">
                Setup incomplete — an Admin is still setting up this project.
              </p>
              {onOpenSetup && can(project, "manage_members") ? (
                <Button variant="outline" onClick={onOpenSetup}>
                  Open project setup
                </Button>
              ) : null}
            </div>
          </main>
        </div>
        <Toaster toasts={toasts} onDismiss={dismissToast} />
      </div>
    );
  }

  if (showConfig) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
        <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
          {header}
          <div className="h-[calc(100vh-8rem)] relative">
            <ConfigTab
              api={api}
              initialIncrement={filters.increment}
              initialConfigs={allConfigs}
              fieldSource={fieldSource}
              fieldsFailed={fieldsFailed}
              onReloadFields={reloadFields}
              onSave={handleConfigSave}
              onCancel={() => setShowConfig(false)}
            />
          </div>
        </div>
        <Toaster toasts={toasts} onDismiss={dismissToast} />
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
      <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">

        {/* TOP RIBBON */}
        {header}

        {/* MAIN LAYOUT */}
        <div className="flex h-[calc(100vh-8rem)] gap-4">

          {/* FILTERS */}
          <aside
            className={`relative shrink-0 transition-[width] duration-300 ease-out ${
              showSidebar ? "basis-[15%] min-w-[220px] max-w-[280px]" : "w-12"
            }`}
          >
            <div className="absolute -right-3 top-4 z-10">
              <Button
                variant="secondary"
                size="icon"
                className="rounded-full border border-slate-200 shadow-md"
                onClick={() => setShowSidebar((prev) => !prev)}
                aria-label={showSidebar ? "Hide filters" : "Show filters"}
                aria-expanded={showSidebar}
                title={showSidebar ? "Hide filters" : "Show filters"}
              >
                {showSidebar ? <ChevronLeft aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
              </Button>
            </div>

            {showSidebar ? (
              <div className="flex h-full flex-col rounded-2xl border border-slate-200 bg-white shadow-sm">
                <div className="border-b border-slate-100 px-4 py-3">
                  <h2 className="text-sm font-semibold text-slate-700">Filters</h2>
                  <p className="text-xs text-slate-500">Refine RFI results</p>
                </div>
                <div className="flex-1 overflow-y-auto p-4">
                  <FiltersPanel
                    filters={filters}
                    setFilters={setFilters}
                    onIncrementChange={handleIncrementChange}
                    search={handleSearch}
                    loadingResults={v.loading}
                  />
                </div>
              </div>
            ) : (
              <div className="h-full rounded-2xl border border-slate-200 bg-white shadow-sm" />
            )}
          </aside>

          {/* RESULTS */}
          <main className="flex min-w-0 flex-1 flex-col gap-3">
            {offline ? (
              <Banner
                tone="slate"
                icon={CloudOff}
                action={<Button size="sm" variant="outline" onClick={v.retry}>Retry</Button>}
              >
                {v.error instanceof TimeoutError ? "The server is slow" : "Offline"} — showing data from{" "}
                {formatDateTime(data?.generatedAt) || "an earlier visit"}. Accept/Reject are paused.
              </Banner>
            ) : null}
            {showAccBanner ? (
              <Banner tone="rose">ACC is disconnected — showing the last synced data. An Admin needs to reconnect this project.</Banner>
            ) : null}
            {warnings.length > 0 ? (
              <Banner>
                {warnings.map((w) => (
                  <p key={w}>{w}</p>
                ))}
              </Banner>
            ) : null}

            <Card className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {/* Thin progress bar: later loads keep the rows visible. */}
              {v.loading && data ? (
                <div className="absolute inset-x-0 top-0 z-10 h-0.5 animate-pulse bg-sky-500" role="progressbar" aria-label="Loading" />
              ) : null}

              <CardHeader className="flex flex-col gap-2 pb-3">
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <h2 ref={resultsHeadingRef} tabIndex={-1} className="text-xl font-semibold leading-none tracking-tight rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">{shownView}</h2>
                    {data ? (
                      <span className="text-sm text-slate-600">
                        {itemCount} {isInc ? "included" : itemCount === 1 ? "result" : "results"}
                      </span>
                    ) : null}
                    {counts.new ? <Badge className="border-sky-200 bg-sky-50 text-sky-700">{counts.new} new</Badge> : null}
                    {counts.updated ? <Badge className="border-violet-200 bg-violet-50 text-violet-700">{counts.updated} updated</Badge> : null}
                    {v.loading && v.slow ? (
                      <span className="text-xs text-slate-500" role="status">Loading {v.view || filters.increment}…</span>
                    ) : null}
                    {v.fromCache && v.loading && data?.generatedAt ? (
                      <span className="text-xs text-slate-500">Saved copy from {formatDateTime(data.generatedAt)}</span>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      variant="outline"
                      className="shadow-sm"
                      onClick={v.markSeen}
                      disabled={!newCount || v.fromCache}
                      title="Clear New/Updated flags up to this view's time"
                    >
                      <Eye className="h-4 w-4" aria-hidden="true" /> Mark all seen
                    </Button>
                    <Button variant="outline" onClick={handleSearch} className="shadow-sm" title="Reload this view">
                      <RefreshCw className={`h-4 w-4 ${v.loading ? "animate-spin motion-reduce:animate-none" : ""}`} aria-hidden="true" /> Refresh
                    </Button>
                    {allowExport ? (
                      <ExportButton
                        data={data}
                        fields={tableFields}
                        lookups={lookups}
                        meta={{ view: shownView, q: filters.searchText }}
                        api={api}
                        onToast={toast}
                      />
                    ) : null}
                  </div>
                </div>
                {activeFlags.length ? (
                  <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Flagged only">
                    <span className="text-xs font-semibold text-slate-600">Flagged only:</span>
                    {activeFlags.map((d) => {
                      const on = shownFlags.includes(d.key);
                      return (
                        <button
                          key={d.key}
                          type="button"
                          aria-pressed={on}
                          title={on ? `Showing only "${d.label}" rows — click to show all` : `Show only rows flagged "${d.label}"`}
                          onClick={() => setSelectedFlags((cur) => toggleFlag(cur, d.key))}
                          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-orange-600 ${
                            on
                              ? "border-orange-700 bg-orange-700 text-white"
                              : "border-orange-300 bg-orange-50 text-orange-900 hover:bg-orange-100"
                          }`}
                        >
                          {d.label}
                          <span className={`rounded-full px-1.5 ${on ? "bg-white/20" : "bg-orange-100"}`}>
                            {flagCountByKey[d.key] ?? 0}
                          </span>
                        </button>
                      );
                    })}
                    {shownFlags.length ? (
                      <button
                        type="button"
                        className="text-xs font-semibold text-slate-600 underline underline-offset-2 hover:text-slate-900"
                        onClick={() => setSelectedFlags([])}
                      >
                        Show all
                      </button>
                    ) : null}
                  </div>
                ) : null}
                <SyncStatus
                  sync={data?.sync}
                  refreshInfo={v.refreshInfo}
                  onSyncNow={v.syncNow}
                  canFullSync={allowFullSync}
                />
              </CardHeader>

              {isInc && data && (data.review?.length || acceptedRows.length || data.rejected?.length) ? (
                <div className="max-h-[40%] min-h-0 shrink-0 px-4 pb-3">
                  <ReviewPanel
                    review={data.review}
                    accepted={acceptedRows}
                    rejected={data.rejected}
                    onDecide={v.decide}
                    canDecide={canDecide}
                    allowDecide={allowDecide}
                    pending={v.pending}
                    onOpen={openDetail}
                  />
                </div>
              ) : null}
              <CardContent className="relative min-h-0 flex-1 overflow-hidden p-0">
                {v.error && !offline ? (
                  <div className="mx-4 mb-2">
                    <Banner tone="rose" action={<Button size="sm" variant="outline" onClick={v.retry}>Retry</Button>}>
                      {errorText}
                      {data ? " Showing the last loaded data." : ""}
                    </Banner>
                  </div>
                ) : null}
                {data ? (
                  <RFITable
                    data={tableRows}
                    flagDefs={flagDefs}
                    fields={tableFields}
                    lookups={lookups}
                    api={api}
                    onToast={toast}
                    canDownload={allowExport}
                    emptyMessage={shownFlags.length ? "No flagged RFIs in this view." : emptyMessage}
                    onOpenRfi={openDetail}
                  />
                ) : v.loading ? (
                  <SkeletonTable />
                ) : (
                  <div className="m-6 flex h-[calc(100%-3rem)] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-10 text-center">
                    <p className="text-base font-medium text-slate-700">RFIs will appear here</p>
                    <p className="text-sm text-slate-500">Pick an increment or run a search from Filters.</p>
                  </div>
                )}
              </CardContent>
            </Card>

          </main>
        </div>
      </div>
      <RFIDetailPanel
        open={!!openRfi}
        rfiId={openRfi?.id}
        openSeq={openRfi?.seq ?? 0}
        row={openPlacement?.row ?? openRfi?.row}
        list={openRfi?.list}
        placement={openPlacement}
        onDecide={v.decide}
        canDecide={canDecide}
        allowDecide={allowDecide}
        pending={v.pending}
        onNavigate={(row) => openDetail(row, openRfi?.list)}
        onClose={closeDetail}
        api={api}
        lookups={lookups}
        canDownload={allowExport}
        onToast={toast}
        toasts={openRfi ? toasts : []}
        onDismissToast={dismissToast}
        focusFallbacks={detailFocusFallbacks}
      />
      {/* While the sheet is open its own copy shows the messages (the modal hides this one). */}
      {openRfi ? null : <Toaster toasts={toasts} onDismiss={dismissToast} />}
    </div>
  );
}
