import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Button } from "@/components/ui/button";
import ProjectSwitcher from "@/components/ProjectSwitcher";
import { AppTitle } from "@/components/BrandMark";
import Toaster from "@/components/Toaster";
import { toastMsByKind, useToast } from "@/hooks/useToast";
import ProjectDetails from "@/components/setup/ProjectDetails";
import ConnectionSection from "@/components/setup/ConnectionSection";
import PlatformProjectSection from "@/components/setup/PlatformProjectSection";
import PeopleSection from "@/components/setup/PeopleSection";
import FieldsSection from "@/components/setup/FieldsSection";
import ArchivedColumnsSection from "@/components/setup/ArchivedColumnsSection";
import LogLayoutsSection from "@/components/setup/LogLayoutsSection";
import ViewsSection from "@/components/setup/ViewsSection";
import SyncStatusLine from "@/components/setup/SyncStatusLine";
import ProjectStatusSection from "@/components/setup/ProjectStatusSection";
import DeleteProjectSection from "@/components/setup/DeleteProjectSection";
import SetupRail from "@/components/setup/SetupRail";
import DocumentTypesSection from "@/components/setup/DocumentTypesSection";
import NyaPartiesSection from "@/components/setup/NyaPartiesSection";
import { BACK_TO_LOG, DEFAULT_KIND, kindParam, kindUi } from "@/lib/itemKinds";
import { enabledKinds } from "@/lib/kindLocation";
import SectionKindTabs from "@/components/setup/SectionKindTabs";
import { SectionTabsContext } from "@/components/setup/sectionTabs";
import { ItemKindProvider } from "@/hooks/useItemKind";
// Loaded on demand: keeps the condition editor out of the first-paint bundle.
const ConditionSettings = React.lazy(() => import("@/components/setup/ConditionSettings"));
import { Note, Section } from "@/components/setup/parts";
import { can } from "@/lib/projects";
import { goToSection } from "@/lib/focus";
import { IMPORTS_UNAVAILABLE, checklistSteps, showChecklist } from "@/lib/setupChecklist";
import { pageSections, railWarning } from "@/lib/setupRail";
import { UNKNOWN_SOURCE_TEXT, knownSource } from "@/lib/sources";
import { normalizeViews } from "@/lib/views";
import { PROJECT_STATUSES, projectKinds, runItemKindChecks, showConditionSettings } from "@/lib/setup";

const VIEWS_TIMEOUT_MS = 8000;

/** Connection + ACC project while the project's detail loads, or after it failed to. */
function DetailPending({ state, onRetry }) {
  if (state === "error") {
    return (
      <Section id="acc" title="ACC">
        <Note tone="error">
          Couldn't load this project's ACC connection and project.{" "}
          {onRetry ? (
            <button type="button" className="font-medium underline underline-offset-2" onClick={onRetry}>
              Try again
            </button>
          ) : null}
        </Note>
      </Section>
    );
  }
  return (
    <Section id="acc" title="ACC">
      <div className="flex flex-col gap-2.5" aria-busy="true" aria-label="Loading the ACC connection and project">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-4 w-2/3 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
        ))}
      </div>
    </Section>
  );
}

/**
 * Opened with a hash (`?page=setup#fields`): scroll to that section (the hash is then cleared
 * from the URL), again whenever `settled`
 * changes (sections above it finish loading and move it), until the user scrolls, clicks or
 * types themselves.
 */
function useScrollToHash(settled) {
  const [target] = useState(() => {
    try {
      return decodeURIComponent(window.location.hash.slice(1));
    } catch {
      return "";
    }
  });
  const userMoved = useRef(false);
  // Used once: drop the hash from the URL (state and query kept), so a later visit to setup
  // (or a reload) doesn't jump to the section again.
  useEffect(() => {
    if (!target || !window.location.hash) return;
    const { pathname, search } = window.location;
    window.history.replaceState(window.history.state, "", `${pathname}${search}`);
  }, [target]);
  useEffect(() => {
    if (!target) return undefined;
    const stop = () => {
      userMoved.current = true;
    };
    const events = ["wheel", "touchstart", "keydown", "pointerdown"];
    for (const e of events) window.addEventListener(e, stop, { passive: true });
    return () => {
      for (const e of events) window.removeEventListener(e, stop);
    };
  }, [target]);
  useEffect(() => {
    if (!target || userMoved.current) return undefined;
    const frame = requestAnimationFrame(() => goToSection(target, { smooth: false }));
    return () => cancelAnimationFrame(frame);
  }, [target, settled]);
}

/**
 * Of `candidates` (section ids the page may show), those whose element is in the document after
 * each commit of the page, and whenever a section mounts or leaves on its own (a MutationObserver
 * on the page's `main`, its direct children only): a section that renders nothing, or not yet, is
 * left out of "On this page". Checked before paint; the state changes only when the list does.
 * Returns [ids, ref for the `main` element].
 */
function useRenderedSections(candidates) {
  const [rendered, setRendered] = useState(null); // "id|id|..." once measured
  const mainRef = useRef(null);
  const key = candidates.join("|");
  const measure = useCallback(() => {
    const next = key
      .split("|")
      .filter((id) => id && document.getElementById(id))
      .join("|");
    setRendered((cur) => (cur === next ? cur : next));
  }, [key]);
  // measuring the DOM after a commit is what a layout effect is for; `measure` bails out when
  // the list is unchanged, so it never loops
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useLayoutEffect(measure);
  useEffect(() => {
    const main = mainRef.current;
    if (!main || typeof MutationObserver === "undefined") return undefined;
    const observer = new MutationObserver(measure);
    observer.observe(main, { childList: true });
    return () => observer.disconnect();
  }, [measure]);
  const ids = rendered === null ? candidates : rendered ? rendered.split("|") : [];
  return [ids, mainRef];
}

const STATUS_TONE = {
  setup: "border-amber-200 bg-amber-50 text-amber-800",
  active: "border-emerald-200 bg-emerald-50 text-emerald-700",
  archived: "border-slate-200 bg-slate-100 text-slate-600",
};

/**
 * Project setup: details, ACC connection, ACC project, people, and placeholders for what comes
 * next. Opened with `?page=setup` by anyone with `manage_members`; Admin-only parts (details,
 * connection actions, ACC project) follow `manage_project` / `connect`. `onProjectChanged`
 * re-reads the project (list + detail) and resolves to the fresh detail. The connection and
 * ACC project sections need the detail (`detailState` "loading" | "ready" | "error").
 */
/** A per-kind section's kind: its own choice while that kind is on, else the log's, else the first on. */
function pickSectionKind(chosen, enabled, logKind) {
  if (chosen && enabled.includes(chosen)) return chosen;
  return enabled.includes(logKind) || !enabled.length ? logKind : enabled[0];
}

export default function ProjectSetupPage({
  api,
  me,
  project,
  projects,
  onSelectProject,
  onShowProjects,
  onBack,
  onOpenHighlights,
  onEditViews,
  onNewProject,
  onOpenAdmin,
  onOpenFirmList,
  onOpenRecentSyncs,
  onProjectChanged,
  onLogout,
  initialNotice,
  detailState = "ready",
  onRetryDetail,
  kind = DEFAULT_KIND,
}) {
  // The setup page follows the header's document type (the project's landing kind unless
  // another is chosen): Fields, NYA columns and Views are the kind's; the project, ACC, people
  // and document types are the project's. The RFI-only sections (scope / received / tags, the
  // starter views) show only while RFIs are on (the page is never on a kind that is off once the
  // detail is in; before it, the list entry's kinds are unknown).
  const ui = kindUi(kind);
  // RFIs on (before the detail is in, the list entry's kinds are unknown): the RFI-only sections
  const rfiOn = detailState !== "ready" || enabledKinds(project).includes(DEFAULT_KIND);
  // Per-kind sections (Fields, NYA columns, Log formats, Views, Highlight rules) each have their
  // own RFIs / Submittals switch (no page-wide one; 2026-12-09 feedback), starting on the kind
  // last chosen on the CA log; a choice here changes that section only.
  const sectionKindList = useMemo(() => projectKinds(project), [project]);
  const [sectionKinds, setSectionKinds] = useState({});
  const logKind = ui.kind;
  // the same fallback as the section's switch (perKind): a choice whose kind was turned off
  // since falls back to an enabled one, so the listing and the actions use one kind
  const viewsKind = pickSectionKind(sectionKinds.views, sectionKindList, logKind);
  const [notice, setNotice] = useState(initialNotice || null);
  // a toast with Undo stays long enough to use it, and stops while hovered or focused
  const { toasts, toast, dismissToast, holdToast } = useToast({ durationMs: toastMsByKind });
  const [connectionKey, setConnectionKey] = useState(0);
  // GET /views: the Views section (with the note for a project still on the old increment
  // setup) and the checklist's "Create the views" step.
  const [viewsListing, setViewsListing] = useState(null); // { projectId, state, listing }
  const canManageMembers = can(project, "manage_members");
  // What the checklist needs from the People and Fields sections, per project (a switch to
  // another project never shows the previous one's answer).
  const [membersFor, setMembersFor] = useState(null); // {projectId, members: array | false}
  const [missingFor, setMissingFor] = useState(null); // {projectId, n: number | null | undefined}
  const projectId = project.id;
  const reportMembers = useCallback((members) => setMembersFor({ projectId, members }), [projectId]);
  const reportMissing = useCallback((n) => setMissingFor({ projectId, n }), [projectId]);
  const members = membersFor?.projectId === projectId ? membersFor.members : null;
  // Each document type's NYA review time as Document types loads / saves it ({days, unit,
  // saved} | false), for the "NYA review times" step.
  const [reviewFor, setReviewFor] = useState(null); // {projectId, byKind}
  const reportReviewTime = useCallback(
    (kind, value) =>
      setReviewFor((cur) => ({ projectId, byKind: { ...(cur?.projectId === projectId ? cur.byKind : {}), [kind]: value } })),
    [projectId]
  );
  const reviewTimes = reviewFor?.projectId === projectId ? reviewFor.byKind : undefined;
  const missingNames = missingFor?.projectId === projectId ? missingFor.n : undefined;
  const settled = `${detailState}|${members ? "m" : ""}|${missingNames ?? ""}|${viewsListing?.state ?? ""}`;
  useScrollToHash(settled);

  /* eslint-disable react-hooks/preserve-manual-memoization -- the deps follow the Views section's own kind (state); the compiler only skips optimising these callbacks */
  const viewsReq = useRef(0);
  // Fetch only (no state change before the reply), so the mount effect sets state only in callbacks.
  const fetchViews = useCallback(() => {
    const req = ++viewsReq.current;
    return api.get(`/views?${kindParam(viewsKind)}`, { timeoutMs: VIEWS_TIMEOUT_MS }).then(
      (raw) => {
        if (req !== viewsReq.current) return;
        const listing = normalizeViews(raw);
        setViewsListing({ projectId, kind: viewsKind, state: listing ? "ready" : "error", listing });
      },
      () => {
        // the Views section says so
        if (req === viewsReq.current) setViewsListing({ projectId, kind: viewsKind, state: "error", listing: null });
      }
    );
  }, [api, projectId, viewsKind]);
  // A retry / reload after a change: a failed listing shows "loading" again; a ready one stays.
  const loadViews = useCallback(() => {
    setViewsListing((cur) =>
      cur?.projectId === projectId && cur.kind === viewsKind && cur.state === "ready" ? cur : { projectId, kind: viewsKind, state: "loading", listing: null }
    );
    return fetchViews();
  }, [fetchViews, projectId, viewsKind]);
  useEffect(() => {
    if (!canManageMembers) return undefined;
    fetchViews();
    return () => {
      viewsReq.current += 1; // drop a reply that lands after unmount
    };
  }, [fetchViews, canManageMembers]);
  /* eslint-enable react-hooks/preserve-manual-memoization */
  const viewsState =
    viewsListing?.projectId === project.id && viewsListing.kind === viewsKind ? viewsListing : { state: "loading", listing: null };
  const conditionSettings = showConditionSettings(canManageMembers);
  // The checklist's "Create the views" step: the shared views (null loading, false failed).
  const sharedViews =
    viewsState.state === "error"
      ? false
      : viewsState.state === "ready"
        ? viewsState.listing.views.filter((v) => v.visibility === "shared")
        : null;


  // The setup steps' "Create the views" is per enabled document type: the page's own kind comes
  // from the Views section's listing, the others are read here (only while the steps show).
  const checklistOn = showChecklist(project);
  // the stored document types (RFIs can be off; the steps follow what is on)
  const kinds = sectionKindList;
  const otherKindsKey = checklistOn ? kinds.filter((k) => k !== viewsKind).join(",") : "";
  const [otherViews, setOtherViews] = useState(null); // {projectId, byKind: {<kind>: array | false}}
  useEffect(() => {
    if (!otherKindsKey) return undefined;
    let live = true;
    const put = (k, value) => {
      if (!live) return;
      setOtherViews((cur) => {
        const byKind = cur?.projectId === projectId ? cur.byKind : {};
        return { projectId, byKind: { ...byKind, [k]: value } };
      });
    };
    for (const k of otherKindsKey.split(",")) {
      api.get(`/views?${kindParam(k)}`, { timeoutMs: VIEWS_TIMEOUT_MS }).then(
        (raw) => {
          const listing = normalizeViews(raw);
          put(k, listing ? listing.views.filter((v) => v.visibility === "shared") : false);
        },
        () => put(k, false)
      );
    }
    return () => {
      live = false;
    };
  }, [api, projectId, otherKindsKey]);
  const viewsByKind = {
    ...(otherViews?.projectId === projectId ? otherViews.byKind : {}),
    [viewsKind]: sharedViews,
  };

  // A platform-project save can clear (or confirm) the ACC account: re-read the connection too.
  const refreshAll = useCallback(async () => {
    const fresh = await onProjectChanged();
    setConnectionKey((k) => k + 1);
    return fresh;
  }, [onProjectChanged]);

  useEffect(() => {
    const previous = document.title;
    document.title = `Project setup · ${project.name || "Project"}`;
    return () => {
      document.title = previous;
    };
  }, [project.name]);

  const canConnect = can(project, "connect");
  const status = PROJECT_STATUSES.find((s) => s.value === project.status);
  const source = knownSource(project);
  // The steps (while setting up, for those who can activate), from the page's data: the ACC
  // read checks from the detail (an older server without them reads "checking"), the review
  // times as Document types reports them. No route says yet whether an ACC export was
  // imported, so the optional import step is left out.
  const detailReady = detailState === "ready";
  const checks = detailReady && project.itemKindChecks && typeof project.itemKindChecks === "object" ? project.itemKindChecks : undefined;
  const steps = checklistOn
    ? checklistSteps({
        project,
        detailReady,
        members,
        missingNames,
        views: viewsByKind,
        kinds,
        checks,
        reviewTimes,
        imports: IMPORTS_UNAVAILABLE,
      })
    : null;
  // After the ACC project is saved: run each enabled type's ACC read check, then re-read the
  // project (its `itemKindChecks`). A check that can't run yet (not syncable) is skipped.
  const kindsKey = kinds.join(",");
  const checkAfterPick = useCallback(async () => {
    const answers = await runItemKindChecks(api, kindsKey.split(","));
    if (answers.some(Boolean)) await onProjectChanged().catch(() => null);
  }, [api, kindsKey, onProjectChanged]);
  // Admins switch types; PMs set each type's review time (and NYA's company or role)
  const showDocumentTypes = can(project, "manage_project") || can(project, "edit_settings");
  // The sections this page may show (same conditions as below); the rail's "On this page" lists
  // those actually rendered (`useRenderedSections`).
  const shownSections = [
    "details",
    "acc",
    showDocumentTypes && "document-types",
    "people",
    canManageMembers && "fields",
    can(project, "edit_settings") && "archived-columns",
    can(project, "edit_settings") && "log-formats",
    canManageMembers && "views",
    conditionSettings && rfiOn && "rules",
    onOpenHighlights && "highlights",
    "project-status",
    can(project, "manage_project") && "delete-project",
  ].filter(Boolean);
  const [renderedSections, mainRef] = useRenderedSections(shownSections);
  const kindOf = (section) => pickSectionKind(sectionKinds[section], sectionKindList, ui.kind);
  const perKind = (section, node) => {
    const k = kindOf(section);
    const tabs =
      sectionKindList.length > 1 ? (
        <SectionKindTabs kinds={sectionKindList} value={k} onChange={(next) => setSectionKinds((cur) => ({ ...cur, [section]: next }))} />
      ) : null;
    return (
      <ItemKindProvider kind={k}>
        <SectionTabsContext.Provider value={tabs}>{node(k)}</SectionTabsContext.Provider>
      </ItemKindProvider>
    );
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
      <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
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
          {/* no page-wide RFIs / Submittals switcher (2026-12-09 feedback): each per-kind
              section has its own (perKind) */}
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

        <div className="mx-auto flex w-full max-w-[73.5rem] flex-col pt-2 lg:flex-row lg:items-start lg:gap-6">
        <SetupRail
          api={api}
          steps={steps}
          sections={pageSections(renderedSections)}
          warning={railWarning(project)}
          unknownSource={!source}
          settled={settled}
          onActivated={onProjectChanged}
          onToast={toast}
        />
        <main ref={mainRef} className="flex w-full min-w-0 max-w-4xl flex-1 flex-col gap-4 pb-10">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-1">
            <h2 className="text-2xl font-semibold tracking-tight text-balance">Project setup</h2>
            <span className="min-w-0 truncate text-base text-slate-500">{project.name || "Untitled project"}</span>
            {status ? (
              <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold leading-4 ${STATUS_TONE[status.value]}`}>
                {status.label}
              </span>
            ) : null}
          </div>

          {notice ? (
            <Note tone={notice.kind === "success" ? "success" : notice.kind === "error" ? "error" : "warning"} onDismiss={() => setNotice(null)}>
              {notice.message}
            </Note>
          ) : null}

          <ProjectDetails
            // re-seed the form whenever the server's name changes
            key={JSON.stringify([project.id, project.name])}
            api={api}
            project={project}
            canEdit={can(project, "manage_project")}
            onSaved={onProjectChanged}
            onToast={toast}
          />
          {!source ? (
            <Section id="acc" title="Source">
              <Note tone="warning">{UNKNOWN_SOURCE_TEXT}</Note>
            </Section>
          ) : detailState === "ready" ? (
            <Section id="acc" title="ACC">
              <ConnectionSection
                api={api}
                project={project}
                canConnect={canConnect}
                refreshKey={connectionKey}
                onChanged={onProjectChanged}
                onToast={toast}
              />
              <SyncStatusLine
                key={`sync-status-${project.id}`}
                api={api}
                project={project}
                canSeeRuns={can(project, "manage_members")}
                onOpenRecentSyncs={onOpenRecentSyncs}
                onRefresh={onProjectChanged}
              />
              <PlatformProjectSection
                api={api}
                project={project}
                canEdit={canConnect}
                connected={!!project.connection?.connected}
                onSaved={refreshAll}
                onPicked={checkAfterPick}
                onToast={toast}
              />
            </Section>
          ) : (
            <DetailPending state={detailState} onRetry={onRetryDetail} />
          )}
          {showDocumentTypes ? (
            <DocumentTypesSection
              key={`document-types-${project.id}`}
              api={api}
              project={project}
              canManage={can(project, "manage_project") && detailState === "ready"}
              canEditSettings={can(project, "edit_settings")}
              onChanged={onProjectChanged}
              onToast={toast}
              onReviewTime={reportReviewTime}
            />
          ) : null}
          {can(project, "edit_settings") && detailState === "ready" ? (
            <NyaPartiesSection key={`nya-${project.id}`} api={api} onToast={toast} />
          ) : null}
          <PeopleSection
            key={`people-${project.id}`}
            api={api}
            me={me}
            canManage={can(project, "manage_members")}
            onChanged={onProjectChanged}
            onToast={toast}
            onMembers={reportMembers}
            onOpenFirmList={onOpenFirmList}
          />
          {can(project, "manage_members")
            ? perKind("fields", (k) => (
                <FieldsSection
                  key={`fields-${project.id}-${k}`}
                  kind={k}
                  api={api}
                  canEdit={can(project, "edit_settings")}
                  onToast={toast}
                  onMissingNames={reportMissing}
                />
              ))
            : null}
          {can(project, "edit_settings")
            ? perKind("archived", (k) => (
                <ArchivedColumnsSection key={`archived-${project.id}-${k}`} kind={k} api={api} projectId={project.id} onToast={toast} />
              ))
            : null}
          {can(project, "edit_settings")
            ? perKind("log-formats", (k) => <LogLayoutsSection key={`log-formats-${project.id}-${k}`} kind={k} api={api} onToast={toast} />)
            : null}
          {canManageMembers
            ? perKind("views", (k) => (
                <ViewsSection
                  key={`views-${project.id}-${k}`}
                  starters={k === DEFAULT_KIND && rfiOn}
                  api={api}
                  project={project}
                  listingState={viewsState}
                  canEditSettings={can(project, "edit_settings")}
                  canEditRules={can(project, "edit_rules")}
                  onChanged={loadViews}
                  onEditViews={onEditViews ? () => onEditViews(k) : undefined}
                  onToast={toast}
                />
              ))
            : null}
          {/* scope / received / tags: the RFI settings (another kind's come with its views) */}
          {conditionSettings && rfiOn ? (
            // one link target for the three sections ("On this page")
            <div id="rules" tabIndex={-1} className="flex scroll-mt-16 flex-col gap-4 focus:outline-none lg:scroll-mt-4">
              {/* RFI-only: their words (Try it) are the RFIs' even when the page is on Submittals */}
              <ItemKindProvider kind={DEFAULT_KIND}>
                <React.Suspense fallback={null}>
                  <ConditionSettings key={`conditions-${project.id}`} api={api} canEdit={can(project, "edit_settings")} onToast={toast} />
                </React.Suspense>
              </ItemKindProvider>
            </div>
          ) : null}

          {onOpenHighlights
            ? perKind("highlights", (k) => (
                <Section
                  id="highlights"
                  title="Highlight rules"
                  description={`Which ${kindUi(k).countMany} get marked for attention, with a named color, in the table and the export.`}
                  actions={
                    <Button variant="outline" onClick={() => onOpenHighlights(k)}>
                      Manage highlights
                      <ArrowRight aria-hidden="true" />
                    </Button>
                  }
                />
              ))
            : null}

          <ProjectStatusSection
            // re-seed the select whenever the server's status changes
            key={JSON.stringify([project.id, project.status])}
            api={api}
            project={project}
            canEdit={can(project, "manage_project")}
            onSaved={onProjectChanged}
            onToast={toast}
          />

          {can(project, "manage_project") ? (
            // Admins only; once deleted, re-reading the project list leaves the project
            <DeleteProjectSection key={`delete-${project.id}`} api={api} project={project} onDeleted={onProjectChanged} />
          ) : null}
        </main>
        </div>
      </div>
      <Toaster toasts={toasts} onDismiss={dismissToast} onHold={holdToast} />
    </div>
  );
}
