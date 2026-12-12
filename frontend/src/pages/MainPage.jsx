import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardContent } from "@/components/ui/card";
import { AlertTriangle, ChevronLeft, ChevronRight, CloudOff, Columns3, Eye, LayoutList, RefreshCw, Wrench } from "lucide-react";
import FiltersPanel from "@/components/filters/FiltersPanel";
import RFITable from "@/components/RFITable";
import PersonTally from "@/components/internal/PersonTally";
import { withDaysLate } from "@/lib/personTally";
import ExportButton from "@/components/ExportButton";
import ConfigTab from "@/components/ConfigTab";
import ReviewPanel from "@/components/ReviewPanel";
import RFIDetailPanel from "@/components/RFIDetailPanel";
import SubmittalDetailPanel from "@/components/SubmittalDetailPanel";
import SyncStatus from "@/components/SyncStatus";
import LiveStatus from "@/components/LiveStatus";
import ProjectSwitcher from "@/components/ProjectSwitcher";
import UserMenu from "@/components/UserMenu";
import FindItem from "@/components/FindItem";
import KindSwitch from "@/components/KindSwitch";
import GroupSwitch from "@/components/GroupSwitch";
import { AppTitle } from "@/components/BrandMark";
import Toaster from "@/components/Toaster";
import { toastMsByKind, useToast } from "@/hooks/useToast";
import { Badge } from "@/components/Badges";
import {
  catalogMissingExportText,
  catalogMissingText,
  columnsWithoutCatalog,
  loadFieldSource,
  readCachedFieldSource,
  sourceColumns,
  unnamedFieldsWarning,
} from "@/lib/fieldCatalog";
import { savedAsToast, upsertInternal } from "@/lib/internalColumnsPanel";
import { backFilterText, fullFailed, isRetryable, leavePending, openProblems, rowsWithEdits, settledProblems } from "@/lib/internalEditing";
import LeaveEditsDialog from "@/components/internal/LeaveEditsDialog";
import UnsavedChip from "@/components/internal/UnsavedChip";
import InternalFields from "@/components/internal/InternalFields";
import { EMPTY_LOOKUPS, normalizeLookups, readCachedLookups, saveCachedLookups } from "@/lib/lookups";
import { formatDateTime } from "@/lib/dates";
import { activeFlagDefs, filterByFlags, flagChip, flagCounts, flagName, toggleFlag } from "@/lib/flags";
import { NotFoundError, TimeoutError, takeOverCellLock, viewPath } from "@/lib/api";
import { TAKE_OVER_FAILED } from "@/lib/cellLocks";
import { useLiveView } from "@/hooks/useLiveView";
import { usePresence } from "@/hooks/usePresence";
import { useCellLock, useEditSession } from "@/hooks/useCellLock";
import { projectKey } from "@/lib/viewCache";
import { can, isProjectGoneError } from "@/lib/projects";
import { useView } from "@/hooks/useView";
import { usePeople } from "@/hooks/usePeople";
import { peopleMap } from "@/lib/people";
import { CURRENT_ROUND, findPlacement } from "@/lib/rfiDetail";
import { readItemParam, writeItemParam } from "@/lib/findItem";
import { REVIEW_HEADING_ID } from "@/lib/focus";
import { clientErrors, emptyCondition } from "@/lib/conditions";
import { describeSetupError } from "@/lib/setup";
import { DEFAULT_GROUP, exportGroupOf, groupFromUrl, searchWithGroup } from "@/lib/viewGroups";
import { DEFAULT_KIND, kindParam, kindUi, numberLabel } from "@/lib/itemKinds";
import { firstReadState, kindHref, switchKinds } from "@/lib/kindLocation";
import { buildNotices, isDisconnectedWarning } from "@/lib/notices";
import { readUiFlag, writeUiFlag } from "@/lib/uiPrefs";
import { ONLY_NEW, filterOnlyNew, isNewOrUpdated, onlyNewEmpty, onlyNewPref } from "@/lib/onlyNew";
import NoticeLine from "@/components/NoticeLine";
import { emptyViewsText, showEmptyViews } from "@/lib/emptyViews";
import { legacyModeNote } from "@/lib/starterViews";
import { initialEditSheet, withoutEditParam } from "@/lib/editLink";
import {
  columnKeys,
  normalizeViews,
  pickerGroups,
  readCachedViews,
  readRememberedView,
  rememberView,
  saveAsBody,
  saveAsOptions,
  saveCachedViews,
  saveViewBody,
  saveViewErrorText,
  searchWithView,
  selectedViewFromUrl,
  viewEmptyMessage,
  viewLoadError,
  viewSummary,
  viewsLoadFailed,
  withView,
} from "@/lib/views";

// Loaded on first Edit / Save as.
const FiltersSheet = lazy(() => import("@/components/filters/FiltersSheet"));
const SaveViewDialog = lazy(() => import("@/components/SaveViewDialog"));
// Loaded on the first "Table columns" click.
const ColumnsPanel = lazy(() => import("@/components/ColumnsPanel"));

const CONFIG_TIMEOUT_MS = 8000;
// "RFIs in no view" runs every shared view over every listed RFI on its first read per change.
const UNLISTED_TIMEOUT_MS = 30000;
const PAGE_CANVAS_COLOR = "#f7f9fc"; // document background behind the page (overscroll areas)

const SCHEMA_FAILED = "Couldn't load the fields — please try again.";
// While another kind's first read runs, its page re-reads the project detail this often.
const FIRST_READ_POLL_MS = 30000;

// Reload a view's rows when any of these change (a Save bumps the version).
const viewLoadKey = (view, keys) => `${view.id}|${view.version}|${view.query ?? ""}|${keys.join(",")}`;

function writeViewToUrl(id) {
  const { pathname, search, hash } = window.location;
  window.history.replaceState({}, "", `${pathname}${searchWithView(search, id)}${hash}`);
}

function writeGroupToUrl(key) {
  const { pathname, search, hash } = window.location;
  window.history.replaceState({}, "", `${pathname}${searchWithGroup(search, key)}${hash}`);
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

function SkeletonTable({ label }) {
  return (
    <div className="flex h-full flex-col gap-3 p-4" aria-busy="true" aria-label={label}>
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
 * One project's views of one document kind (`kind`: RFIs, or Submittals when the project has
 * them on). `api` is scoped to the project (`api.forProject(id)`) and App keys this page by
 * project id and kind, so switching either starts from a clean state.
 * `project`: list entry + detail ({id, name, status, permissions, connection?, sync?, itemKinds?,
 * kinds?}). `onSwitchKind(kind)`: the header switch; `onRefreshProject()`: re-reads the detail
 * (polled while another kind's first read runs).
 */
export default function MainPage({
  api,
  me,
  project,
  projects,
  onSelectProject,
  onShowProjects,
  onOpenSetup,
  onOpenHighlights,
  onOpenDashboard,
  onNewProject,
  onOpenAdmin,
  onProjectGone,
  onLogout,
  initialNotice,
  initialEdit = null,
  onInitialEditDone,
  kind = DEFAULT_KIND,
  onSwitchKind,
  onRefreshProject,
}) {
  const projectId = project.id;
  const ui = kindUi(kind);
  const isRfi = ui.kind === DEFAULT_KIND;
  // the detail panel of the page's kind (one shared shell, a body per kind)
  const DetailPanel = isRfi ? RFIDetailPanel : SubmittalDetailPanel;
  const { reading: firstRead, sourceName } = firstReadState(project, ui.kind);
  const isSetup = project.status === "setup";
  const allowDecide = can(project, "decide");
  const allowExport = can(project, "export");
  const allowSettings = can(project, "edit_settings");
  const allowFullSync = can(project, "connect");

  const { toasts, toast, dismissToast, holdToast } = useToast({ initialNotice, durationMs: toastMsByKind });

  // Saved views, always asked by id: the cached listing first, then GET /views. A failed GET
  // keeps the cached copy and says so (a 404 / 403 = the project went away, never "no views").
  const [listing, setListing] = useState(() => readCachedViews(projectId, kind));
  const [listingErr, setListingErr] = useState(null); // the last GET /views failure, null = fine
  // A project still marked with the old increment setup: said loudly (its views still load).
  const modeNote = legacyModeNote(listing);
  // The listing came from the server this visit (not the cached copy): the "No views yet"
  // state waits for it, so a stale cache never flashes it.
  const [listingFresh, setListingFresh] = useState(false);

  const v = useView(api, { projectId, onToast: toast, kind });
  const tableApiRef = useRef(null);
  // the Show row's end, where the table puts its ⓘ (help + row colours) and "Here now"
  const [tableTools, setTableTools] = useState(null);
  const editsRef = useRef(v.edits);
  useEffect(() => {
    editsRef.current = v.edits;
  }, [v.edits]);
  // Commit an open NYA editor (its value lands in the pending edits) before anything that
  // moves away from the table: a switch, an export, Table columns, the detail panel.
  const stopTableEditing = useCallback(() => {
    const grid = tableApiRef.current;
    if (grid && !grid.isDestroyed?.()) grid.stopEditing();
  }, []);
  // A view or group switch with failed / conflicting NYA changes asks first (in the app, never a
  // browser confirm): Retry, Discard and switch, or Stay. `proceed` runs the switch.
  const [leavePrompt, setLeavePrompt] = useState(null);
  const leaveCheckedRef = useRef(false);
  const waitForSavesRef = useRef(v.waitForSaves);
  waitForSavesRef.current = v.waitForSaves;
  // Commit the open editor and wait for its save (and any in flight) before checking: a save
  // that fails after the switch would otherwise be lost with the cleared edits.
  const guardLeave = useCallback(
    async (proceed, target) => {
      const grid = tableApiRef.current;
      const editing = grid && !grid.isDestroyed?.() ? grid.getEditingCells?.().length ?? 0 : 0;
      const saving = Object.values(editsRef.current || {}).some((e) => e.status === "saving");
      // nothing open or in flight: check now (the switch stays immediate)
      const problems = editing || saving
        ? await settledProblems(stopTableEditing, () => waitForSavesRef.current?.(), () => editsRef.current)
        : openProblems(editsRef.current);
      if (!problems.length) return proceed();
      setLeavePrompt({ ...leavePending(problems, target), proceed });
    },
    [stopTableEditing]
  );
  // Export: commit the open editor, wait for the saves, then read the rows; unresolved failed /
  // conflicting changes stop it with a message (the file would hold the old value).
  const beforeExport = useCallback(async () => {
    const problems = await settledProblems(stopTableEditing, () => waitForSavesRef.current?.(), () => editsRef.current);
    if (!problems.length) return null;
    const n = problems.length;
    return `${n} NYA ${n === 1 ? "change isn't" : "changes aren't"} saved — retry or discard ${n === 1 ? "it" : "them"} before exporting.`;
  }, [stopTableEditing]);
  useEffect(() => {
    const onUnload = (e) => {
      const grid = tableApiRef.current;
      const editing = grid && !grid.isDestroyed?.() ? grid.getEditingCells().length : 0;
      if (editing || Object.keys(editsRef.current || {}).length) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
    window.addEventListener("beforeunload", onUnload);
    return () => window.removeEventListener("beforeunload", onUnload);
  }, []);
  const { load } = v;

  const viewsReqRef = useRef(0);
  // Read through a ref, so a new callback from App never re-fetches the listing.
  const projectGoneRef = useRef(onProjectGone);
  useEffect(() => {
    projectGoneRef.current = onProjectGone;
  }, [onProjectGone]);
  const reloadViews = useCallback(() => {
    const req = ++viewsReqRef.current;
    api.get(`/views?${kindParam(kind)}`, { timeoutMs: CONFIG_TIMEOUT_MS }).then(
      (raw) => {
        if (req !== viewsReqRef.current) return;
        const next = normalizeViews(raw);
        if (next) {
          setListing(next);
          setListingFresh(true);
          setEditorListingReady(true);
          setListingErr(null);
        } else {
          setListingErr(new Error("unexpected views listing"));
        }
      },
      (e) => {
        if (req !== viewsReqRef.current) return;
        setListingErr(e);
        if (isProjectGoneError(e)) projectGoneRef.current?.(projectId);
      }
    );
  }, [api, projectId, kind]);
  // The views editor mounts only on a listing read after it was opened: it snapshots the
  // listing it starts with, so a stale cached copy would edit old versions.
  const [editorListingReady, setEditorListingReady] = useState(false);
  const [showConfig, setShowConfigState] = useState(
    () =>
      initialEditSheet({
        search: window.location.search,
        initialEdit,
        canEditRules: can(project, "edit_rules"),
      }) === "views"
  );
  const setShowConfig = useCallback((open) => {
    if (open) {
      setEditorListingReady(false);
      setListingErr(null); // an older failure must not stand for the read starting now
    }
    setShowConfigState(open);
  }, []);
  // Read on open and whenever the editor opens or closes (a view may have changed meanwhile);
  // a project still in setup reads it only for the editor ("Edit views" from setup).
  useEffect(() => {
    if ((!isSetup && !firstRead) || showConfig) reloadViews();
    return () => {
      viewsReqRef.current += 1; // drop a reply that lands after unmount
    };
  }, [reloadViews, isSetup, showConfig, firstRead]);
  useEffect(() => {
    if (listing) saveCachedViews(projectId, listing, kind);
  }, [listing, projectId, kind]);
  // Another kind's first read: re-read the project now and then, so the list opens when done.
  useEffect(() => {
    if (!firstRead || !onRefreshProject) return undefined;
    const t = setInterval(() => onRefreshProject(), FIRST_READ_POLL_MS);
    return () => clearInterval(t);
  }, [firstRead, onRefreshProject]);

  // 404 on a view: the view was deleted meanwhile, so reload the listing (if the project itself
  // is gone, /views fails too and the app moves on). 403: the project went away mid-session.
  useEffect(() => {
    if (!isProjectGoneError(v.error)) return;
    if (v.error instanceof NotFoundError) reloadViews();
    else onProjectGone?.(projectId);
  }, [v.error, onProjectGone, projectId, reloadViews]);

  const [showSidebar, setShowSidebar] = useState(true);
  // `?edit=views` (or the setup page's "Edit views") opens the views editor once, with
  // edit_rules (`showConfig` above); the link leaves the URL.
  useEffect(() => {
    const { pathname, search, hash } = window.location;
    const url = `${pathname}${search}${hash}`;
    const cleaned = withoutEditParam(url);
    if (cleaned !== url) window.history.replaceState(window.history.state, "", cleaned);
    onInitialEditDone?.();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- once, on mount
  const [selectedFlags, setSelectedFlags] = useState([]); // "Flagged only" filter (flag keys)
  // RFI detail panel: the open RFI and the list it was opened from (Previous / Next order).
  // `seq` changes per open/step so the panel always fetches fresh detail.
  const [openRfi, setOpenRfi] = useState(null);
  const openSeqRef = useRef(0);
  const openDetail = useCallback((row, list) => {
    if (!row?.id) return;
    stopTableEditing();
    openSeqRef.current += 1;
    setOpenRfi({ id: row.id, row, list: Array.isArray(list) ? list : [row], seq: openSeqRef.current });
  }, [stopTableEditing]);
  // Opened by its number (Find RFI or the ?rfi= link): any stored RFI, in this view or not;
  // the number stays in the URL while it is open, so the link can be shared.
  // The link is searched once: cleared when that search answers (no re-search when the box
  // remounts after Table columns); a link that opened nothing leaves the URL.
  // (per kind: `?rfi=` on the RFI page, `?submittal=` on the submittal page)
  const [initialRfi, setInitialRfi] = useState(() => readItemParam(window.location.search, ui.kind));
  const initialRfiDone = useCallback((opened) => {
    setInitialRfi("");
    if (!opened) writeItemParam("", ui.kind);
  }, [ui.kind]);
  const findProjectGone = useCallback(() => onProjectGone?.(projectId), [onProjectGone, projectId]);
  const openFound = useCallback((found) => {
    if (!found?.id) return;
    openSeqRef.current += 1;
    const row = { id: found.id, [ui.numberKey]: found.number, title: found.title };
    // a submittal hit is a revision row (the newest NYA took part in); "rev N" typed or in the
    // link asks for that revision, opened once the detail names its rows
    if (Number.isInteger(found.revision)) row.revision = found.revision;
    const wantRevision = Number.isInteger(found.wantRevision) ? found.wantRevision : null;
    // an RFI's "round N" typed or in the link: that review round's row, once the detail names
    // the rounds (the RFI opens on its own row first)
    // without one, a reopened RFI opens on its newest round NYA took part in ("current")
    const askedRound = Number.isInteger(found.wantRound) ? found.wantRound : null;
    const wantRound = askedRound ?? (ui.kind === DEFAULT_KIND ? CURRENT_ROUND : null);
    setOpenRfi({ id: found.id, row, list: [row], seq: openSeqRef.current, byNumber: true, wantRevision, wantRound });
    // a link only for a numbered item (an unnumbered submittal has nothing to link by)
    writeItemParam(found.number || "", ui.kind, wantRevision ?? row.revision ?? null, askedRound);
  }, [ui.numberKey, ui.kind]);
  const closeDetail = useCallback(() => {
    setOpenRfi(null);
    writeItemParam("", ui.kind);
  }, [ui.kind]);
  // another project or kind (App keys this page by both) does not inherit the link
  useEffect(() => () => writeItemParam("", ui.kind), [ui.kind]);
  const resultsHeadingRef = useRef(null);
  // Needs review starts collapsed (the log gets the height); each person's choice is remembered.
  const [reviewOpen, setReviewOpen] = useState(() => readUiFlag(me?.oid, "reviewOpen", false));
  const changeReviewOpen = useCallback(
    (next) => {
      setReviewOpen(next);
      writeUiFlag(me?.oid, "reviewOpen", next);
    },
    [me?.oid]
  );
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
  // The search box starts empty and narrows the view's saved search.
  const [filters, setFilters] = useState({ searchText: "" });
  // The text the shown rows were searched with (typed but not yet searched text is not a filter).
  const [searchedText, setSearchedText] = useState("");

  const filtersRef = useRef(filters);
  const loadedKeyRef = useRef(""); // viewLoadKey of the saved-view rows last asked for
  useEffect(() => {
    filtersRef.current = filters;
  }, [filters]);

  // The project's field catalog: column names, formatting types (v1-imported configs carry no
  // `type`) and the ConfigTab picker. Cached copy at once, fresh copy in the background.
  const [fieldSource, setFieldSource] = useState(() => readCachedFieldSource(projectId, kind));
  const [fieldsFailed, setFieldsFailed] = useState(false);
  const fieldsReqRef = useRef(0);
  const reloadFields = useCallback(() => {
    const req = ++fieldsReqRef.current;
    loadFieldSource(api, projectId, { timeoutMs: CONFIG_TIMEOUT_MS }, kind)
      .then((source) => {
        if (req !== fieldsReqRef.current) return;
        setFieldSource(source);
        setFieldsFailed(false);
      })
      .catch(() => {
        // the cached source (or built-ins only) still applies
        if (req === fieldsReqRef.current) setFieldsFailed(true);
      });
  }, [api, projectId, kind]);
  useEffect(() => {
    reloadFields();
    return () => {
      fieldsReqRef.current += 1; // drop a reply that lands after unmount
    };
  }, [reloadFields]);
  // People / location names: cached copy at once, fresh copy in the background (never blocks).
  const [lookups, setLookups] = useState(() => readCachedLookups(projectId, kind) || EMPTY_LOOKUPS);
  useEffect(() => {
    let cancelled = false;
    api
      .get("/lookups", { timeoutMs: CONFIG_TIMEOUT_MS })
      .then((res) => {
        if (cancelled || !res) return;
        const next = normalizeLookups(res);
        // Unchanged names (the usual case): keep the same object, so the table's columns and
        // cells are not rebuilt and force-refreshed on every open.
        const nextText = JSON.stringify(next);
        setLookups((prev) => (JSON.stringify(prev) === nextText ? prev : next));
        saveCachedLookups(projectId, next, kind);
      })
      .catch(() => {}); // cached names (or "Unknown user") still show
    return () => {
      cancelled = true;
    };
  }, [api, projectId, kind]);

  // The page is light only: drop a leftover dark class and tint the canvas behind the page
  // (overscroll) while it is shown.
  useEffect(() => {
    const html = document.documentElement;
    html.classList.remove("dark");
    html.style.backgroundColor = PAGE_CANVAS_COLOR;
    return () => {
      html.style.backgroundColor = "";
    };
  }, []);

  // The increments config cache older builds kept: nothing reads it any more.
  useEffect(() => {
    try {
      window.localStorage.removeItem(projectKey(projectId, "increments"));
    } catch {
      /* storage blocked: nothing to remove */
    }
  }, [projectId]);

  // ------------------------------------------------------------------ saved views

  const [viewId, setViewId] = useState(null);
  // The shown group: from the URL's ?show= (links share it), else "With NYA
  // now"; per user, never saved into the view nor remembered per view.
  const [group, setGroup] = useState(() => groupFromUrl(window.location.search));
  const groupRef = useRef(group);
  const selectedView = useMemo(
    () => (listing && viewId ? listing.views.find((x) => x.id === viewId) ?? null : null),
    [listing, viewId]
  );
  const viewGroups = useMemo(() => pickerGroups(listing), [listing]);
  // Table and export columns: the view's saved columns.
  const tableFields = useMemo(() => sourceColumns(selectedView?.columns || [], fieldSource, { viewId: selectedView?.id ?? null }), [selectedView, fieldSource]);

  // Open the rows of `view` with its saved columns; a switch empties the search box.
  const openView = useCallback(
    (view, switching) => {
      if (switching && !leaveCheckedRef.current) {
        guardLeave(() => {
          leaveCheckedRef.current = true;
          try {
            openViewRef.current(view, true);
          } finally {
            leaveCheckedRef.current = false;
          }
        }, view.name);
        return;
      }
      const keys = columnKeys(view.columns);
      loadedKeyRef.current = viewLoadKey(view, keys);
      setViewId(view.id);
      rememberView(projectId, view.id, kind);
      writeViewToUrl(view.id);
      if (switching) setFilters((f) => ({ ...f, searchText: "" }));
      const q = switching ? "" : filtersRef.current.searchText;
      setSearchedText(q);
      load(view.id, q, keys, groupRef.current);
    },
    [load, projectId, guardLeave, kind]
  );
  const openViewRef = useRef(openView);
  openViewRef.current = openView;

  const handleGroupChange = (key) => {
    if (key === groupRef.current) return;
    guardLeave(() => {
      groupRef.current = key;
      setGroup(key);
      writeGroupToUrl(key);
      if (selectedView) openView(selectedView, false);
    });
  };

  // Pick the view (URL, remembered, first shared, first of mine) whenever the listing changes,
  // and reload its rows when a save changed it.
  const syncSelection = useCallback(() => {
    if (!listing) return;
    const id = selectedViewFromUrl(listing, window.location.search, viewId ?? readRememberedView(projectId, kind));
    const view = id ? listing.views.find((x) => x.id === id) : null;
    if (!view) {
      loadedKeyRef.current = "";
      setViewId(null);
      return;
    }
    const keys = columnKeys(view.columns);
    if (viewLoadKey(view, keys) !== loadedKeyRef.current) openView(view, view.id !== viewId);
  }, [listing, viewId, projectId, openView, kind]);
  useEffect(() => {
    if (!isSetup && !firstRead) syncSelection();
  }, [isSetup, firstRead, syncSelection]);

  // Filter edits: one unsaved draft per view (kept when switching away and back).
  const [drafts, setDrafts] = useState({});
  const draft = viewId ? drafts[viewId] ?? null : null;
  const setDraft = useCallback((id, next) => setDrafts((d) => ({ ...d, [id]: next })), []);
  const dropDraft = useCallback(
    (id) =>
      setDrafts((d) => {
        const next = { ...d };
        delete next[id];
        return next;
      }),
    []
  );

  const [schemaState, setSchemaState] = useState({ schema: null, error: null });
  const loadSchema = useCallback(() => {
    setSchemaState({ schema: null, error: null });
    api.get(`/conditions/schema?${kindParam(kind)}`, { timeoutMs: CONFIG_TIMEOUT_MS }).then(
      (schema) => setSchemaState({ schema, error: null }),
      (e) => setSchemaState({ schema: null, error: describeSetupError(e, SCHEMA_FAILED) })
    );
  }, [api, kind]);
  const schema = schemaState.schema;

  const summary = useMemo(() => viewSummary(selectedView, { draft, schema }), [selectedView, draft, schema]);
  const canSave = !!selectedView?.canEdit && summary.dirty;
  // The collapsed filter bar: only the last searched text is an active filter (not what is
  // typed but not searched yet); unsaved view edits are shown apart (a dot), never counted.
  const activeCount = useMemo(() => (searchedText.trim() ? 1 : 0), [searchedText]);
  const unsaved = summary.dirty;
  const showFiltersLabel = useMemo(() => {
    const notes = [activeCount ? `${activeCount} active` : "", unsaved ? "unsaved view changes" : ""].filter(Boolean);
    return notes.length ? `Show filters (${notes.join(", ")})` : "Show filters";
  }, [activeCount, unsaved]);
  const [saving, setSaving] = useState(false);
  const [saveErrors, setSaveErrors] = useState(null);

  const handleViewChange = (id) => {
    const view = listing?.views.find((x) => x.id === id);
    if (!view || id === viewId) return;
    setSaveErrors(null);
    openView(view, true);
  };

  // The Edit sheet; `before` is the draft to put back on Cancel.
  const [sheet, setSheet] = useState({ open: false, before: null });
  // The sheet and dialog stay mounted once used (close animations, focus return).
  const [editorUsed, setEditorUsed] = useState(false);
  const openSheet = () => {
    if (!selectedView) return;
    setEditorUsed(true);
    if (!schema) loadSchema();
    setSaveErrors(null);
    setSheet({ open: true, before: draft });
    if (!draft) setDraft(selectedView.id, selectedView.filter ?? emptyCondition(kind));
  };
  const cancelSheet = () => {
    if (selectedView) {
      if (sheet.before) setDraft(selectedView.id, sheet.before);
      else dropDraft(selectedView.id);
    }
    setSaveErrors(null);
    setSheet({ open: false, before: null });
  };
  const tryBody = useMemo(() => {
    if (!schema || !draft || !selectedView || clientErrors(draft, schema).length) return null;
    return { kind: ui.kind, target: "filter", condition: draft, viewId: selectedView.id };
  }, [schema, draft, selectedView, ui.kind]);

  const saveFilter = async () => {
    if (!selectedView || !draft || saving) return;
    const id = selectedView.id;
    setSaving(true);
    setSaveErrors(null);
    try {
      const saved = await api.put(viewPath(id), saveViewBody(selectedView, draft), { timeoutMs: CONFIG_TIMEOUT_MS });
      if (saved?.id) setListing((l) => withView(l, saved));
      else reloadViews();
      dropDraft(id);
      setSheet({ open: false, before: null });
      toast(`${selectedView.name} saved.`, "info");
    } catch (e) {
      // Stale: take the current copy (new version) and keep the edit, so Save works next time.
      if (e?.body?.error === "stale_view" && e.body.view) setListing((l) => withView(l, e.body.view));
      setSaveErrors(saveViewErrorText(e));
    } finally {
      setSaving(false);
    }
  };

  const discardDraft = () => {
    if (selectedView) dropDraft(selectedView.id);
    setSaveErrors(null);
  };

  const [saveAsOpen, setSaveAsOpen] = useState(false);
  const { canShared, sharedReason } = saveAsOptions(project, listing);
  const openSaveAs = () => {
    setSheet((s) => ({ ...s, open: false })); // the edit stays as a draft
    setEditorUsed(true);
    setSaveAsOpen(true);
  };
  // Returns error lines for the dialog, or null when saved (the dialog then closes).
  const saveAs = async ({ name, visibility, copyInternalColumns = false }) => {
    const source = selectedView;
    try {
      const created = await api.post(
        "/views",
        saveAsBody(source, summary.dirty ? draft : null, { name, visibility, copyInternalColumns, kind }),
        { timeoutMs: CONFIG_TIMEOUT_MS }
      );
      if (source) dropDraft(source.id);
      setSaveAsOpen(false);
      if (created?.id) {
        setListing((l) => withView(l, created));
        openView(created, true);
      } else {
        reloadViews();
      }
      for (const t of savedAsToast({ ...created, name: created?.name || name.trim() }, source?.name ?? "the view")) {
        toast(t.text, t.kind);
      }
      if (created?.copiedInternalColumns?.length) reloadFields();
      return null;
    } catch (e) {
      return saveViewErrorText(e);
    }
  };

  const handleSearch = () => {
    if (selectedView) openView(selectedView, false);
  };

  // "Table columns": the side panel for the view open in the table. A fresh `key`
  // per open restarts its draft; it stays mounted after closing (close animation, focus return).
  // It is pinned to the view it opened on (`viewId`, the one the table shows) and closes when
  // the table moves to another view, so it never edits a view other than the one shown.
  const [columnsPanel, setColumnsPanel] = useState({ open: false, key: 0, viewId: null });
  const openColumns = (forId = viewId) => {
    stopTableEditing();
    setColumnsPanel((p) => ({ open: true, key: p.key + 1, viewId: forId ?? null }));
  };
  const closeColumns = useCallback(() => setColumnsPanel((p) => ({ ...p, open: false })), []);
  if (columnsPanel.open && columnsPanel.viewId !== (viewId ?? null)) setColumnsPanel((p) => ({ ...p, open: false }));
  const columnsView = useMemo(
    () => (listing && columnsPanel.viewId ? listing.views.find((x) => x.id === columnsPanel.viewId) ?? null : null),
    [listing, columnsPanel.viewId]
  );
  const columnsButtonRef = useRef(null);
  const columnsFocusFallbacks = useCallback(() => [columnsButtonRef.current], []);
  // The returned view replaces the listed one; its new version reloads the rows.
  const handleColumnsSavedView = (view) => setListing((l) => withView(l, view));
  // NYA columns a write returned (created, renamed, archived): into the field source at once,
  // so the table and the panel show them before the next field-source load.
  const mergeInternalColumns = useCallback((columns) => setFieldSource((s) => upsertInternal(s, columns)), []);
  const openFullSettings = () => {
    closeColumns();
    setShowConfig(true);
  };
  // Edit views → "Open Table columns": back to the table with the sheet open on the view being
  // edited (opened in the table first when another one is shown). A switch with unsaved NYA
  // changes asks first, while Edit views is still open: Stay keeps Edit views.
  // Only where the table offers Table columns itself.
  const canOpenColumns = allowSettings && !isSetup && !firstRead;
  const openColumnsFor = (id) => {
    const target = listing?.views?.find((x) => x.id === id) ?? null;
    if (!target || target.id === selectedView?.id) {
      setShowConfig(false);
      openColumns(selectedView?.id ?? viewId);
      return;
    }
    guardLeave(() => {
      setShowConfig(false);
      leaveCheckedRef.current = true;
      try {
        openView(target, true);
      } finally {
        leaveCheckedRef.current = false;
      }
      openColumns(target.id);
    }, target.name);
  };
  const canOpenSetup = !!onOpenSetup && can(project, "manage_members");
  // Project setup scrolled to Fields (the setup page owns the `fields` anchor).
  const openSetupFields = () => {
    const { pathname, search } = window.location;
    window.history.replaceState({}, "", `${pathname}${search}#fields`);
    onOpenSetup();
  };
  // Project setup scrolled to the archived NYA columns (after a Text -> Person convert).
  const openSetupArchived = () => {
    const { pathname, search } = window.location;
    window.history.replaceState({}, "", `${pathname}${search}#archived-columns`);
    onOpenSetup();
  };

  // ------------------------------------------------------------------ derived view state

  const data = v.data;
  // The view is named by its name (v.view is its id, never shown); a view with a review pile
  // plays the increment's part (review panel, Accept/Reject).
  const shownView = selectedView?.name || data?.view || "";
  const isInc = !!data?.hasReview;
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
  // An RFI opened by its number: its row in this view's results, if the view lists it.
  // The open item's current row in the view, whatever the bucket (live values arrive there).
  const openViewRow = useMemo(() => {
    if (!openRfi || !data) return null;
    for (const b of ["items", "review", "rejected"]) {
      const r = (data[b] || []).find((x) => x?.id === openRfi.id);
      if (r) return r;
    }
    return null;
  }, [openRfi, data]);
  const openListedRow = useMemo(() => {
    if (!openRfi?.byNumber || !data) return null;
    const all = [...(data.items || []), ...(data.review || []), ...(data.rejected || [])];
    return all.find((r) => r?.id === openRfi.id) || null;
  }, [openRfi, data]);
  // Another revision row of the open submittal ("Open rev N", a link's rev), or another review
  // round row of the open RFI ("Open round N", a link's round; target {id, round, rfiId}): the
  // loaded row when the view lists it (Previous / Next keep the list), else the row by its id.
  const openRevision = useCallback(
    (target) => {
      if (!target?.id || !openRfi) return;
      const all = data ? [...(data.items || []), ...(data.review || []), ...(data.rejected || [])] : [];
      const loaded = all.find((r) => r?.id === target.id);
      const base = openRfi.row || {};
      const round = Number.isInteger(target.round) ? target.round : null;
      const row = loaded || {
        id: target.id,
        [ui.numberKey]: base[ui.numberKey],
        title: base.title,
        ...(round !== null ? { round, rfiId: target.rfiId } : { revision: target.revision }),
      };
      const inList = Array.isArray(openRfi.list) && openRfi.list.some((r) => r?.id === target.id);
      stopTableEditing();
      openSeqRef.current += 1;
      setOpenRfi({ id: row.id, row, list: inList ? openRfi.list : [row], seq: openSeqRef.current, byNumber: !loaded && !!openRfi.byNumber });
      if (openRfi.byNumber) writeItemParam(row[ui.numberKey] || "", ui.kind, target.revision ?? null, round);
    },
    [openRfi, data, ui.numberKey, ui.kind, stopTableEditing]
  );
  // NYA fields re-read after a carry-forward (or its Undo) wrote cells
  const [nyaReadSeq, setNyaReadSeq] = useState(0);
  const counts = data?.counts || {};
  const warnings = useMemo(() => data?.warnings || [], [data]);
  // The group switch shows when the server answers with groups; while another group loads (no
  // rows yet) it keeps the last counts so the control does not jump away.
  const [shownGroupCounts, setShownGroupCounts] = useState(null);
  const responseGroupCounts = data?.groupCounts ?? null;
  if (data && responseGroupCounts !== shownGroupCounts) setShownGroupCounts(responseGroupCounts);
  // Exports follow (and name) the group the rows came from.
  const exportGroup = exportGroupOf(responseGroupCounts, data, group);
  const historyUnread = Number(data?.coverage?.historyUnread ?? 0);
  const detailUnread = Number(data?.coverage?.detailUnread ?? 0);
  const detailFailing = Number(data?.notices?.detailFailing ?? 0);
  const filesFailing = Number(data?.notices?.filesFailing ?? 0);
  const companyUnknown = data?.notices?.companyUnknown === true;
  const goneFromAcc = Number(data?.notices?.goneFromAcc ?? 0);
  const detailWaiting = Number(data?.notices?.detailWaiting ?? 0);
  // reopened RFIs kept in "With NYA now" until the ACC log confirms their new round (everyone)
  const roundsUnconfirmed = Number(data?.roundsUnconfirmed ?? 0);
  const ungrouped = Number(data?.notices?.ungrouped ?? 0);
  const offline = v.fromCache && !!v.error;
  const canDecide = isInc && !!data && !v.fromCache;
  const newCount = (counts.new ?? 0) + (counts.updated ?? 0);
  const itemCount = counts.items ?? (data?.items || []).length;
  const reviewCount = (data?.review || []).length;
  const emptyMessage = viewEmptyMessage({ hasReview: isInc, reviewCount, q: searchedText, kind });
  const errorText = viewLoadError(v.error, shownView);
  // Another kind's "With NYA now" with nothing in it: say so, with the way to all of them
  // ("Show all" is taken by the highlight chips in the same row).
  const nothingWithNya =
    !isRfi && !!data && !v.loading && !v.fromCache && !searchedText && (data.group ?? group) === DEFAULT_GROUP &&
    !(data.items || []).length && !(data.review || []).length && !(data.rejected || []).length;
  const loadingName = shownView || "this view";
  // Orange flags: chips per active rule (with counts) filter the table to flagged rows.
  const flagDefs = useMemo(() => data?.flagDefs || [], [data]);
  const activeFlags = useMemo(() => activeFlagDefs(flagDefs), [flagDefs]);
  const flagCountByKey = useMemo(() => flagCounts(data?.items, activeFlags), [data, activeFlags]);
  const shownFlags = useMemo(
    () => selectedFlags.filter((k) => activeFlags.some((d) => d.key === k)),
    [selectedFlags, activeFlags]
  );
  // The Excel export follows the highlight filter: only the highlighted rows, named in the file.
  const exportHighlightFilter = useMemo(
    () =>
      shownFlags.length
        ? { keys: shownFlags, names: activeFlags.filter((d) => shownFlags.includes(d.key)).map(flagName) }
        : null,
    [shownFlags, activeFlags]
  );
  // "Only new and updated": the table keeps only rows tagged New / Updated for this user (the
  // tags' own `newState`), on top of the highlight chips. Remembered per user and view in this
  // browser; another view reads its own choice.
  const onlyNewKey = onlyNewPref(projectId, viewId);
  const [onlyNewState, setOnlyNewState] = useState({ key: null, on: false });
  if (onlyNewState.key !== onlyNewKey) setOnlyNewState({ key: onlyNewKey, on: readUiFlag(me?.oid, onlyNewKey, false) });
  const onlyNew = onlyNewState.key === onlyNewKey ? onlyNewState.on : readUiFlag(me?.oid, onlyNewKey, false);
  const toggleOnlyNew = useCallback(() => {
    const next = !onlyNew;
    setOnlyNewState({ key: onlyNewKey, on: next });
    writeUiFlag(me?.oid, onlyNewKey, next);
  }, [onlyNew, onlyNewKey, me?.oid]);
  const flaggedRows = useMemo(() => filterByFlags(data?.items || [], shownFlags), [data, shownFlags]);
  // what the toggle would show: the count on it
  const onlyNewCount = useMemo(() => flaggedRows.filter(isNewOrUpdated).length, [flaggedRows]);
  // Pending NYA edits shown in their rows; only edited row objects change (one row re-renders).
  const editedRows = useMemo(
    () => rowsWithEdits(filterOnlyNew(flaggedRows, onlyNew), v.edits),
    [flaggedRows, onlyNew, v.edits]
  );
  const allowEditInternal = can(project, "edit_internal");
  // Every NYA column the view lists (shown in the table or not), for the detail panel.
  const viewNyaColumns = useMemo(() => {
    const byKey = new Map((fieldSource?.internal || []).map((c) => [c.key, c]));
    return (selectedView?.columns || []).map((c) => byKey.get(c?.key)).filter((c) => c && !c.archivedAt);
  }, [fieldSource, selectedView]);
  // Person labels: the view's map (every answer's `internalPeople`, merged by the view state),
  // filled in from the project's people list for ids no answer named yet (a teammate's live
  // value). The list is read only while the view lists a Person column, in memory only.
  const viewHasPerson = viewNyaColumns.some((c) => c.type === "person");
  const people = usePeople(viewHasPerson ? api : null, { canManage: can(project, "manage_members") });
  const directoryLabels = useMemo(() => peopleMap(people.people || []), [people.people]);
  const viewPeople = data?.internalPeople;
  const tablePeople = useMemo(() => ({ ...directoryLabels, ...(viewPeople || {}) }), [directoryLabels, viewPeople]);
  const exportLookups = useMemo(() => ({ ...lookups, internalPeople: tablePeople }), [lookups, tablePeople]);
  // A refresh answer's people stamp moved (a rename, initials, a status): read the people list
  // again and re-resolve the labels the view holds (no row reload).
  const peopleStampRef = useRef(null);
  const { mergePeople } = v;
  const reloadPeople = people.reload;
  // the Person picker's people (grid editor and detail panel): the project's list, in memory
  const canManagePeople = can(project, "manage_members");
  const personPicker = useMemo(
    () => ({
      people: people.people,
      canSeeInactive: !!people.canSeeInactive,
      canManage: canManagePeople,
      loading: !!people.loading,
      error: people.error ?? null,
      reload: reloadPeople,
      onOpenSetup: canManagePeople && onOpenSetup ? onOpenSetup : null,
    }),
    [people.people, people.canSeeInactive, people.loading, people.error, reloadPeople, canManagePeople, onOpenSetup]
  );
  useEffect(() => {
    const stamp = v.peopleStamp;
    if (stamp == null) return;
    const before = peopleStampRef.current;
    peopleStampRef.current = stamp;
    if (before == null || before === stamp || !viewHasPerson) return;
    reloadPeople().then((list) => {
      if (Array.isArray(list)) mergePeople(peopleMap(list));
    });
  }, [v.peopleStamp, viewHasPerson, reloadPeople, mergePeople]);
  // A cut note: its whole text is read into the row, then the editor opens on it (never on the
  // preview). The effect below opens it once the row with the whole text is in the table.
  const pendingCutRef = useRef(null);
  const handleEditCut = useCallback(
    async (row, column) => {
      const opened = openSeqRef.current;
      const ok = await v.loadFullInternal(row.id, column.key);
      if (!ok) {
        toast(fullFailed(kind), "error");
        return;
      }
      // a double-click opened the item meanwhile: its first click's editor never opens
      if (openSeqRef.current !== opened) return;
      pendingCutRef.current = { rfiId: row.id, key: column.key };
    },
    [v, toast, kind]
  );
  const [backOnly, setBackOnly] = useState(false);
  // the "Engr" tally strip (RFI views, "With NYA now" only): its table filter, cleared on a
  // view or group change; it re-reads its counts with every rows answer and after a value save
  const [tallyFilter, setTallyFilter] = useState(null);
  const showTally = isRfi && group === DEFAULT_GROUP && !!selectedView;
  useEffect(() => setTallyFilter(null), [viewId, group, projectId]);
  // while filtered to overdue: the rows carry their days late and come worst first (the same
  // array as without the filter otherwise)
  const overdueDays = showTally && tallyFilter?.overdue ? tallyFilter.daysLate : null;
  const tableRows = useMemo(() => withDaysLate(editedRows, overdueDays), [editedRows, overdueDays]);
  // a fresh rows answer or a saved value (both replace `data`; never the cached copy) moves it,
  // once per burst (300 ms)
  const [tallyRefresh, setTallyRefresh] = useState(0);
  useEffect(() => {
    if (!data || v.fromCache) return undefined;
    const t = setTimeout(() => setTallyRefresh((n) => n + 1), 300);
    return () => clearTimeout(t);
  }, [data, v.fromCache]);
  // the strip counts included + needs review: its filter narrows both lists
  const tallyIds = useMemo(
    () => (showTally && tallyFilter ? new Set(tallyFilter.ids.map(String)) : null),
    [showTally, tallyFilter]
  );
  const inTally = useCallback((rows) => (tallyIds ? (rows || []).filter((r) => tallyIds.has(String(r?.id))) : rows), [tallyIds]);
  // the Needs review list is narrowed by the same filter: its rows carry the days late too
  const reviewRows = useMemo(() => withDaysLate(inTally(data?.review), overdueDays), [inTally, data?.review, overdueDays]);
  // what the filtered table (with "Back with NYA") and the review list show: the announced count
  const tallyShown = useMemo(() => {
    if (!tallyIds) return null;
    const table = tableRows.filter((r) => tallyIds.has(String(r?.id)) && (!backOnly || r?._backWithNya)).length;
    return table + (isInc ? (data?.review || []).filter((r) => tallyIds.has(String(r?.id))).length : 0);
  }, [tallyIds, tableRows, backOnly, isInc, data]);
  // "Back with NYA" is off for submittals in this release (always blank): no chip
  // (counted over the highlighted rows, like "Only new and updated": each toggle names its own count)
  const backCount = useMemo(() => (isRfi ? flaggedRows.filter((r) => r?._backWithNya).length : 0), [flaggedRows, isRfi]);
  useEffect(() => {
    if (!backCount) setBackOnly(false);
  }, [backCount]);
  useEffect(() => {
    const want = pendingCutRef.current;
    const grid = tableApiRef.current;
    if (!want || !grid || grid.isDestroyed?.()) return;
    const row = tableRows.find((r) => r?.id === want.rfiId);
    if (!row || (Array.isArray(row._internalTrunc) && row._internalTrunc.includes(want.key))) return;
    pendingCutRef.current = null;
    const id = setTimeout(() => {
      const node = grid.getRowNode?.(String(want.rfiId));
      if (node && node.rowIndex != null) grid.startEditingCell({ rowIndex: node.rowIndex, colKey: want.key });
    }, 0);
    return () => clearTimeout(id);
  }, [tableRows]);
  const handleEditInternal = useCallback(
    // `lockOpts` = this tab's reservation of the cell ({lease, session}): the save frees it
    (row, column, value, lockOpts) =>
      v.setInternal(row, column, value, { onArchived: reloadFields, onPersonRefused: reloadPeople, ...(lockOpts || {}) }),
    [v.setInternal, reloadFields, reloadPeople] // eslint-disable-line react-hooks/exhaustive-deps
  );

  // ------------------------------------------------------------------ live updates
  // One stream per tab and view (table and detail panel share it): teammates' NYA values and
  // who is editing which cell. Off (server switch, older server) = today's behaviour, silently.
  const [editSession, renewEditSession] = useEditSession();
  const cellLockRef = useRef(null);
  const { reloadQuietly, setLiveCoverage, holdInternal } = v;
  const live = useLiveView({
    api,
    projectId,
    viewId: v.view,
    session: editSession,
    dispatch: v.dispatch,
    readAt: v.readAt,
    // a view without NYA columns: presence only, once its server rows are here
    rowsLoaded: !!data && !v.fromCache,
    data,
    onColumns: () => {
      reloadFields();
      reloadQuietly();
    },
    onResync: reloadQuietly,
    onReload: reloadQuietly,
    onUnlock: (u) => cellLockRef.current?.handleUnlock(u),
    onBadSession: renewEditSession,
  });
  useEffect(() => {
    setLiveCoverage({ coveredSince: live.coveredSince, covered: live.covered });
  }, [setLiveCoverage, live.coveredSince, live.covered]);
  // live presence: this tab's focused cell (the table) or open item (the detail panel)
  const presence = usePresence({ api, viewId: v.view, session: editSession, status: live.status, helloSeq: live.helloSeq });
  const panelRow = openPlacement?.row ?? openListedRow ?? openRfi?.row;
  const panelLabel = openRfi ? numberLabel(panelRow, ui) : null;
  const { setPanel } = presence;
  // on a view change too: the new view starts with no position, the panel may still be open
  useEffect(() => {
    setPanel(openRfi?.id ? { item: String(openRfi.id), label: panelLabel, column: null } : null);
  }, [setPanel, openRfi?.id, panelLabel, v.view]);
  // the table's one polite status line: countdown, idle save
  const [announcement, setAnnouncement] = useState(null);
  const onAnnounce = useCallback((text) => setAnnouncement({ text, at: Date.now() }), []);
  // "Edit here" (my other tab holds the cell): the table takes it over and opens the editor
  const takeOverRef = useRef(null);
  const onEditHere = useCallback((row, column) => void takeOverRef.current?.(row, column), []);
  const cellLock = useCellLock({
    api,
    viewId: v.view,
    session: editSession,
    renewSession: renewEditSession,
    liveStatus: live.status,
    locks: live.locks,
    onHeld: holdInternal,
    onAnnounce,
    onEditHere,
    toast,
    kind,
  });
  useEffect(() => {
    cellLockRef.current = cellLock;
  });
  // Take over a cell (people with project settings; anyone from their own other tab) -> true
  // when it is this tab's now (or nobody held it any more).
  const takeOverCell = useCallback(
    async (row, column) => {
      try {
        await takeOverCellLock(api, v.view, { itemId: row.id, columnId: column.id ?? column.key.slice(4), session: editSession });
        return true;
      } catch (e) {
        if (e?.status === 404) return true; // nothing to take over: the editor reserves it itself
        toast(TAKE_OVER_FAILED, "warning");
        return false;
      }
    },
    [api, v.view, editSession, toast]
  );
  // Every re-send carries this tab's session: a reservation a failed save of ours kept is
  // matched (and freed) by it, never answered as "your other tab is editing".
  const resend = useCallback(
    (rfiId, column, opts) => v.retryInternal(rfiId, column, { session: editSession, ...(opts || {}) }),
    [v, editSession]
  );
  // Retry of a held edit waits while someone else still edits the cell (says so instead).
  const retryCell = useCallback(
    (rfiId, column, opts) => (cellLock.retryAllowed(rfiId, column.key) ? resend(rfiId, column, opts) : null),
    [cellLock, resend]
  );
  // Loud, not silent: people who can name fields hear about ACC fields that have none.
  const unnamedWarning = allowSettings ? unnamedFieldsWarning(fieldSource?.catalog) : "";
  // GET /fields failed and nothing is cached: the view's custom columns can't be shown. Said on
  // the page (with Retry) and by the export, never dropped silently.
  const catalogMissing = fieldsFailed ? columnsWithoutCatalog(selectedView?.columns, fieldSource) : 0;
  // ACC disconnected: one red banner with what to do (the server's warning says the same).
  const showAccBanner = project.connection?.connected === false || warnings.some(isDisconnectedWarning);
  // Every other notice on one quiet line, duplicates dropped.
  // Managers (the response carries `notices`): RFIs NYA took part in that no shared view lists,
  // read after the rows (never in their way) and again only when the server's view stamp moved
  // (a sync, a decision, a rule change: `viewStamp`), never on every rows response.
  const [unlisted, setUnlisted] = useState(null);
  // (RFIs only: the "in no view" check reads RFI views)
  const managerNotices = isRfi && !!data?.notices && !v.fromCache;
  const rowsStamp = data?.viewStamp ?? null;
  useEffect(() => {
    if (!managerNotices) return undefined;
    let alive = true;
    api.get("/coverage/unlisted", { timeoutMs: UNLISTED_TIMEOUT_MS }).then(
      (res) => alive && setUnlisted(res && typeof res === "object" ? res : null),
      (err) => {
        // a coverage hint: the view itself is fine without it, but a failed check is said
        console.warn(`${ui.nounPlural} outside views: check failed`, err);
        if (alive) setUnlisted({ failed: true });
      }
    );
    return () => {
      alive = false;
    };
  }, [api, managerNotices, rowsStamp, ui.nounPlural]);
  const notices = useMemo(
    () =>
      buildNotices({
        warnings,
        historyUnread,
        goneFromAcc,
        ungrouped,
        detailWaiting,
        unlisted: managerNotices ? unlisted : null,
        kind,
        sourceName,
        detailUnread,
        detailFailing,
        filesFailing,
        companyUnknown,
        roundsUnconfirmed,
      }),
    [warnings, historyUnread, goneFromAcc, ungrouped, detailWaiting, unlisted, managerNotices, kind, sourceName, detailUnread, detailFailing, filesFailing, companyUnknown, roundsUnconfirmed]
  );

  const header = (
    <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white/80 px-6 py-4 shadow-sm backdrop-blur">
      <div className="flex min-w-0 items-center gap-3">
        <AppTitle compact />
        <span className="h-6 w-px shrink-0 bg-slate-200" aria-hidden="true" />
        <ProjectSwitcher
          projects={projects}
          projectId={projectId}
          onChange={onSelectProject}
          onShowAll={onShowProjects}
          onOpenSetup={onOpenSetup}
          onOpenDashboard={onOpenDashboard && isRfi ? () => onOpenDashboard(viewId) : undefined}
          onNewProject={onNewProject}
          isAdmin={!!me?.isAdmin}
          onOpenAdmin={onOpenAdmin}
        />
      </div>
      <KindSwitch
        kinds={switchKinds(project, ui.kind)}
        value={ui.kind}
        hrefFor={(k) => kindHref(projectId, k)}
        onSwitch={onSwitchKind ? (k) => guardLeave(() => onSwitchKind(k)) : undefined}
      />

      <div className="flex flex-wrap items-center justify-end gap-3">
        {!isSetup && !showConfig ? (
          <FindItem
            api={api}
            onOpen={openFound}
            initialNumber={initialRfi}
            onInitialDone={initialRfiDone}
            onProjectGone={findProjectGone}
          />
        ) : null}
        {allowSettings && !isSetup && !showConfig && !firstRead ? (
          <Button ref={columnsButtonRef} variant="outline" onClick={() => openColumns()} aria-haspopup="dialog">
            <Columns3 className="h-4 w-4" aria-hidden="true" />
            Table columns
          </Button>
        ) : null}
        <UserMenu name={me?.name} onLogout={onLogout} />
      </div>
    </header>
  );

  // The leave prompt for unsaved NYA changes: on the table page and in Edit views (its
  // "Open Table columns" asks before it leaves the editor).
  const leaveDialog = (
    <LeaveEditsDialog
      pending={leavePrompt}
      onStay={() => setLeavePrompt(null)}
      onRetry={() => {
        leavePrompt?.problems
          .filter((e) => isRetryable(e.status))
          .forEach((e) => {
            const column = tableFields.find((f) => f.key === e.key)?.internal;
            if (column) resend(e.rfiId, column, { onArchived: reloadFields });
          });
        setLeavePrompt(null);
      }}
      onDiscard={() => {
        const p = leavePrompt;
        setLeavePrompt(null);
        p?.problems.forEach((e) => v.discardInternal(e.rfiId, e.key));
        p?.proceed();
      }}
    />
  );

  if (showConfig) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
        <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
          {header}
          <div className="h-[calc(100vh-8rem)] relative">
            {editorListingReady ? (
              <ConfigTab
                api={api}
                onCancel={() => setShowConfig(false)} // closing re-reads the listing
                viewsListing={listing}
                initialViewId={selectedView?.id ?? null}
                onOpenColumns={canOpenColumns ? openColumnsFor : null}
                onViewsSaved={(view) => setListing((l) => withView(l, view))}
              />
            ) : listingErr ? (
              <Banner
                tone="rose"
                action={
                  <div className="flex gap-2">
                    <Button size="sm" variant="outline" onClick={reloadViews}>
                      Retry
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setShowConfig(false)}>
                      Back
                    </Button>
                  </div>
                }
              >
                Couldn&apos;t load the views to edit.
              </Banner>
            ) : (
              <div
                className="flex h-full flex-col gap-3 rounded-2xl border border-slate-200 bg-white p-6"
                aria-busy="true"
                aria-label="Loading the views"
              >
                {[0, 1, 2].map((i) => (
                  <div key={i} className="h-5 w-1/2 animate-pulse rounded bg-slate-100 motion-reduce:animate-none" />
                ))}
              </div>
            )}
          </div>
        </div>
        {leaveDialog}
        <Toaster toasts={toasts} onDismiss={dismissToast} />
      </div>
    );
  }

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

  if (firstRead && !isSetup) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
        <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
          {header}
          <main className="flex min-h-[calc(100vh-8rem)] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white/60">
            <div className="flex max-w-xl flex-col items-center gap-3 px-6 text-center" role="status">
              <span className="flex h-12 w-12 items-center justify-center rounded-full border border-sky-200 bg-sky-50 text-sky-700">
                <RefreshCw className="h-6 w-6 animate-spin [animation-duration:2.5s] motion-reduce:animate-none" aria-hidden="true" />
              </span>
              <p className="text-base font-medium text-pretty text-slate-800">
                Reading {ui.countMany} from {sourceName || "the source"}.
              </p>
              <p className="text-sm text-pretty text-slate-600">
                The first read takes a few minutes; the list fills in as it goes.
              </p>
            </div>
          </main>
        </div>
        <Toaster toasts={toasts} onDismiss={dismissToast} />
      </div>
    );
  }

  if (showEmptyViews({ fresh: listingFresh, listing })) {
    const empty = emptyViewsText({ canManageMembers: canOpenSetup });
    return (
      <div className="min-h-screen bg-gradient-to-br from-white via-slate-50 to-sky-50 text-slate-900">
        <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
          {header}
          <main className="flex min-h-[calc(100vh-8rem)] items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-white/60">
            <div className="flex max-w-xl flex-col items-center gap-3 px-6 text-center" role="status">
              <span className="flex h-12 w-12 items-center justify-center rounded-full border border-slate-200 bg-slate-50 text-slate-600">
                <LayoutList className="h-6 w-6" aria-hidden="true" />
              </span>
              <p className="text-base font-medium text-pretty text-slate-800">{empty.title}</p>
              <p className="text-sm text-pretty text-slate-600">{empty.body}</p>
              {modeNote ? <p className="text-sm text-pretty text-amber-800">{modeNote}</p> : null}
              {empty.button ? (
                <Button variant="outline" onClick={onOpenSetup}>
                  {empty.button}
                </Button>
              ) : null}
            </div>
          </main>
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
                aria-label={showSidebar ? "Hide filters" : showFiltersLabel}
                aria-expanded={showSidebar}
                title={showSidebar ? "Hide filters" : showFiltersLabel}
              >
                {showSidebar ? <ChevronLeft aria-hidden="true" /> : <ChevronRight aria-hidden="true" />}
              </Button>
            </div>

            {showSidebar ? (
              <div className="flex h-full flex-col rounded-2xl border border-slate-200 bg-white shadow-sm">
                <div className="border-b border-slate-100 px-4 py-3">
                  <h2 className="text-sm font-semibold text-slate-700">Filters</h2>
                  <p className="text-xs text-slate-500">Refine {ui.noun} results</p>
                </div>
                <div className="flex-1 overflow-y-auto p-4">
                  <FiltersPanel
                    filters={filters}
                    setFilters={setFilters}
                    search={handleSearch}
                    loadingResults={v.loading}
                    views={viewGroups}
                    viewId={selectedView?.id ?? null}
                    onViewChange={handleViewChange}
                    summary={summary}
                    canSave={canSave}
                    saving={saving}
                    saveErrors={sheet.open ? null : saveErrors}
                    onEdit={openSheet}
                    onSave={saveFilter}
                    onDiscard={discardDraft}
                    onSaveAs={openSaveAs}
                  />
                </div>
              </div>
            ) : (
              // a mouse target only: the chevron above is the announced, focusable control
              // (a presentational box, never a hidden interactive one)
              <div
                role="presentation"
                data-testid="filters-strip"
                onClick={() => setShowSidebar(true)}
                className="flex h-full w-full cursor-pointer flex-col items-center gap-2 rounded-2xl border border-slate-200 bg-white pt-14 shadow-sm transition-colors hover:bg-slate-50"
              >
                <span className="rotate-180 text-xs font-semibold text-slate-600 [writing-mode:vertical-rl]">Filters</span>
                {activeCount ? (
                  <span
                    data-testid="filters-active"
                    className="flex h-5 min-w-5 items-center justify-center rounded-full bg-sky-100 px-1 text-[11px] font-semibold tabular-nums text-sky-800"
                  >
                    {activeCount}
                  </span>
                ) : null}
                {unsaved ? <span data-testid="filters-unsaved" className="h-2 w-2 rounded-full bg-amber-500" /> : null}
              </div>
            )}
          </aside>

          {/* RESULTS */}
          <main className="flex min-w-0 flex-1 flex-col gap-2">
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
            {listingErr ? (
              <Banner
                tone="rose"
                action={<Button size="sm" variant="outline" onClick={reloadViews}>Retry</Button>}
              >
                {viewsLoadFailed(listing, listingErr).error}
              </Banner>
            ) : null}
            {modeNote ? <Banner>{modeNote}</Banner> : null}
            {showAccBanner ? (
              <Banner tone="rose">ACC is disconnected — showing the last synced data. An Admin needs to reconnect this project.</Banner>
            ) : null}
            {unnamedWarning ? (
              <Banner
                action={
                  onOpenSetup && can(project, "manage_members") ? (
                    <Button size="sm" variant="outline" onClick={onOpenSetup}>Name fields</Button>
                  ) : null
                }
              >
                {unnamedWarning}
              </Banner>
            ) : null}
            {catalogMissing ? (
              <Banner action={<Button size="sm" variant="outline" onClick={reloadFields}>Retry</Button>}>
                {catalogMissingText(catalogMissing)}
              </Banner>
            ) : null}
            <NoticeLine notices={notices} onOpenRfi={openFound} dismissKey={projectId} onDismissed={() => resultsHeadingRef.current?.focus()} />

            <Card className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {/* Thin progress bar: later loads keep the rows visible. */}
              {v.loading && data ? (
                <div className="absolute inset-x-0 top-0 z-10 h-0.5 animate-pulse bg-sky-500" role="progressbar" aria-label="Loading" />
              ) : null}

              <CardHeader className="flex flex-col gap-2 space-y-0 px-4 pb-2 pt-3">
                <div data-testid="results-title-row" className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 ${v.loading ? "min-w-0" : "xl:shrink-0"}`}>
                    <h2 ref={resultsHeadingRef} tabIndex={-1} className="text-xl font-semibold leading-none tracking-tight rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600">{shownView}</h2>
                    {data ? (
                      <span className="text-sm text-slate-600">
                        {itemCount} {isInc ? "included" : itemCount === 1 ? "result" : "results"}
                      </span>
                    ) : null}
                    {counts.new ? <Badge className="border-sky-200 bg-sky-50 text-sky-700">{counts.new} new</Badge> : null}
                    {counts.updated ? <Badge className="border-violet-200 bg-violet-50 text-violet-700">{counts.updated} updated</Badge> : null}
                    {v.loading && v.preparing ? (
                      <span className="text-xs text-slate-500" role="status">
                        Preparing {loadingName}… the first load after an update can take up to half a minute.
                      </span>
                    ) : v.loading && v.slow ? (
                      <span className="text-xs text-slate-500" role="status">Loading {loadingName}…</span>
                    ) : null}
                    {v.fromCache && v.loading && data?.generatedAt ? (
                      <span className="text-xs text-slate-500">Saved copy from {formatDateTime(data.generatedAt)}</span>
                    ) : null}
                  </div>

                  <div className="flex min-w-0 flex-wrap items-center gap-2 xl:flex-nowrap xl:justify-end">
                    <div className="flex min-w-0 items-center gap-x-3">
                      <LiveStatus status={live.status} />
                      <SyncStatus
                        sync={data?.sync}
                        refreshInfo={v.refreshInfo}
                        onSyncNow={v.syncNow}
                        canFullSync={allowFullSync}
                      />
                    </div>
                    <Button
                      variant="outline"
                      size="sm"
                      className="shadow-sm"
                      onClick={v.markSeen}
                      disabled={!newCount || v.fromCache}
                      title="Clear New/Updated flags up to this view's time"
                    >
                      <Eye className="h-4 w-4" aria-hidden="true" /> Mark all seen
                    </Button>
                    <Button variant="outline" size="sm" onClick={handleSearch} className="shadow-sm" title="Reload this view">
                      <RefreshCw className={`h-4 w-4 ${v.loading ? "animate-spin motion-reduce:animate-none" : ""}`} aria-hidden="true" /> Refresh
                    </Button>
                    {allowExport ? (
                      <ExportButton
                        data={data}
                        fields={tableFields}
                        lookups={exportLookups}
                        meta={{ view: shownView, q: searchedText, viewId: data?.viewId ?? selectedView?.id }}
                        group={exportGroup}
                        api={api}
                        onToast={toast}
                        fieldsWarning={catalogMissing ? catalogMissingExportText(catalogMissing) : ""}
                        onBeforeExport={beforeExport}
                        nyaColumns={viewNyaColumns}
                        highlightFilter={exportHighlightFilter}
                      />
                    ) : null}
                  </div>
                </div>
                {/* One row on wide screens: which RFIs, the table toggles, highlights, then ⓘ and "Here now". */}
                <div data-testid="results-show-row" className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
                {shownGroupCounts ? (
                  <GroupSwitch value={group} counts={shownGroupCounts} onChange={handleGroupChange} />
                ) : null}
                {data && (backCount || onlyNewCount || onlyNew) ? (
                  <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Table filters">
                    {onlyNewCount || onlyNew ? (
                      <Button
                        size="sm"
                        variant={onlyNew ? "default" : "outline"}
                        aria-pressed={onlyNew}
                        onClick={toggleOnlyNew}
                        title={onlyNew ? `Showing only ${ui.countMany} new or updated for you — click to show all` : `Show only ${ui.countMany} tagged New or Updated for you`}
                      >
                        {ONLY_NEW} <span className="tabular-nums">({onlyNewCount})</span>
                      </Button>
                    ) : null}
                    {backCount ? (
                    <Button
                      size="sm"
                      variant={backOnly ? "default" : "outline"}
                      aria-pressed={backOnly}
                      onClick={() => setBackOnly((b) => !b)}
                      title={`Show only ${ui.countMany} back with NYA for a new round`}
                    >
                      {backFilterText(backCount)}
                    </Button>
                    ) : null}
                  </div>
                ) : null}
                {/* highlights, ⓘ and "Here now" wrap together (never ⓘ alone on a line) */}
                <div className="flex min-w-0 flex-auto flex-wrap items-center gap-x-5 gap-y-1.5">
                {activeFlags.length || onOpenHighlights ? (
                  <div className="flex flex-wrap items-center gap-2">
                    {activeFlags.length ? (
                      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Highlighted:">
                        <span className="text-xs font-semibold text-slate-600">Highlighted:</span>
                        {activeFlags.map(flagChip).map(({ key, name, color }) => {
                          const on = shownFlags.includes(key);
                          return (
                            <button
                              key={key}
                              type="button"
                              aria-pressed={on}
                              title={on ? `Showing only "${name}" rows — click to show all` : `Show only rows highlighted "${name}"`}
                              onClick={() => setSelectedFlags((cur) => toggleFlag(cur, key))}
                              style={
                                on
                                  ? { background: color.marker, borderColor: color.marker, color: "#fff" }
                                  : { background: color.chip.bg, borderColor: color.chip.border, color: color.chip.text }
                              }
                              className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-700"
                            >
                              {name}
                              <span className="rounded-full bg-white/60 px-1.5 text-slate-900">
                                {flagCountByKey[key] ?? 0}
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
                    {onOpenHighlights ? (
                      <button
                        type="button"
                        onClick={onOpenHighlights}
                        className="text-xs font-semibold text-sky-800 underline decoration-sky-800/30 underline-offset-2 hover:decoration-sky-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
                      >
                        Manage highlights
                      </button>
                    ) : null}
                  </div>
                ) : null}
                <div ref={setTableTools} className="flex shrink-0 items-center gap-3 whitespace-nowrap text-xs text-slate-600" />
                </div>
                </div>
              </CardHeader>

              {isInc && data && (data.review?.length || acceptedRows.length || data.rejected?.length) ? (
                <div className="max-h-[40%] min-h-0 shrink-0 px-4 pb-2">
                  <ReviewPanel
                    open={reviewOpen}
                    onOpenChange={changeReviewOpen}
                    review={reviewRows}
                    accepted={inTally(acceptedRows)}
                    rejected={inTally(data.rejected)}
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
                  <>
                  <UnsavedChip
                    edits={v.edits}
                    fields={tableFields}
                    onRetryAll={(list) => list.forEach((e) => resend(e.rfiId, e.column))}
                    onDiscardAll={(list) => list.forEach((e) => v.discardInternal(e.rfiId, e.key))}
                    onShow={(edit) => {
                      const grid = tableApiRef.current;
                      const node = grid?.getRowNode?.(String(edit.rfiId));
                      if (!grid || !node) return;
                      grid.ensureNodeVisible(node, "middle");
                      grid.setFocusedCell(node.rowIndex, edit.key);
                    }}
                  />
                  {nothingWithNya ? (
                    <div className="mx-4 mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-xl border border-slate-200 bg-slate-50/70 px-4 py-3 text-sm" role="status">
                      <span className="font-medium text-slate-700">Nothing with NYA right now.</span>
                      <button
                        type="button"
                        onClick={() => handleGroupChange("all")}
                        className="font-semibold text-sky-800 underline decoration-sky-800/30 underline-offset-2 hover:decoration-sky-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
                      >
                        See all {ui.countMany} NYA took part in
                      </button>
                    </div>
                  ) : null}
                  {showTally ? (
                    <PersonTally
                      api={api}
                      projectId={projectId}
                      viewId={viewId}
                      viewCreatedAt={selectedView?.createdAt ?? null}
                      columns={fieldSource?.internal}
                      refreshKey={tallyRefresh}
                      filter={tallyFilter}
                      onFilter={setTallyFilter}
                      shown={tallyShown}
                      noun={ui.countMany}
                      canChangeOverdueBy={can(project, "edit_settings") && can(project, "manage_members")}
                      userId={me?.oid}
                    />
                  ) : null}
                  <RFITable
                    data={tableRows}
                    backOnly={backOnly}
                    idFilter={showTally && tallyFilter ? tallyFilter.ids : null}
                    onEditCut={handleEditCut}
                    onGridReadyApi={(gridApi) => {
                      tableApiRef.current = gridApi;
                    }}
                    canEditInternal={allowEditInternal}
                    readOnlyInternal={!!v.fromCache || v.loading}
                    lastChange={v.lastChange}
                    onEditInternal={handleEditInternal}
                    onRetryInternal={retryCell}
                    onDismissSuggestions={v.dismissSuggestions}
                    locks={live.locks}
                    presence={live.presence}
                    onPresence={presence.setTable}
                    toolsSlot={tableTools}
                    flash={v.flash}
                    edits={v.edits}
                    canTakeOver={allowSettings}
                    cellLock={cellLock}
                    lockEditing={cellLock.editing}
                    onTakeOver={takeOverCell}
                    takeOverRef={takeOverRef}
                    onFlashExpire={v.expireFlash}
                    onReviewInternal={(row) => openDetail(row)}
                    announcement={announcement}
                    flagDefs={flagDefs}
                    fields={tableFields}
                    lookups={lookups}
                    internalPeople={tablePeople}
                    personPicker={personPicker}
                    api={api}
                    onToast={toast}
                    canDownload={allowExport}
                    emptyMessage={
                      onlyNew
                        ? onlyNewEmpty(ui, { highlighted: shownFlags.length > 0 })
                        : shownFlags.length
                          ? `No highlighted ${ui.countMany} in this view.`
                          : emptyMessage
                    }
                    onOpenRfi={openDetail}
                  />
                  </>
                ) : v.loading ? (
                  <SkeletonTable label={`Loading ${ui.nounPlural}`} />
                ) : (
                  <div className="m-6 flex h-[calc(100%-3rem)] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-10 text-center">
                    <p className="text-base font-medium text-slate-700">{ui.nounPlural} will appear here</p>
                    <p className="text-sm text-slate-500">
                      {viewGroups.length
                        ? "Pick a view or run a search from Filters."
                        : "No views yet — save one from Filters, or ask your PM to share one."}
                    </p>
                  </div>
                )}
              </CardContent>
            </Card>

          </main>
        </div>
      </div>
      <DetailPanel
        open={!!openRfi}
        rfiId={openRfi?.id}
        itemId={openRfi?.id}
        openSeq={openRfi?.seq ?? 0}
        row={openPlacement?.row ?? openListedRow ?? openRfi?.row}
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
        notInView={openRfi?.byNumber && data && !openListedRow ? shownView || "" : null}
        bodyProps={{
          ...(isRfi
            ? { onOpenRound: openRevision, wantRound: openRfi?.wantRound ?? null }
            : {
                onOpenRevision: openRevision,
                wantRevision: openRfi?.wantRevision ?? null,
                reviewDays: data?.meta?.reviewBusinessDays ?? null,
              }),
          // the NYA carry-forward: a submittal revision row, or a later RFI review round row
          carry: {
            api,
            viewId: selectedView?.id,
            canEdit: allowEditInternal && !v.fromCache && !(openRfi?.byNumber && data && !openListedRow),
            onToast: toast,
            onCarried: () => {
              setNyaReadSeq((n) => n + 1);
              v.reloadQuietly();
            },
          },
        }}
        nyaFields={
          openRfi && viewNyaColumns.length ? (
            <InternalFields
              key={`${selectedView?.id}|${openRfi.id}|${nyaReadSeq}`}
              api={api}
              viewId={selectedView?.id}
              rfiId={openRfi.id}
              columns={viewNyaColumns}
              edits={v.edits}
              canEdit={allowEditInternal && !v.fromCache}
              notInView={!!(openRfi.byNumber && data && !openListedRow)}
              backSince={(openPlacement?.row ?? openListedRow)?._backWithNya ?? null}
              onSave={(column, value, baseVersion, baseValue, lockOpts) =>
                v.setInternal(openPlacement?.row ?? openListedRow ?? { id: openRfi.id }, column, value, {
                  baseVersion,
                  baseValue,
                  onArchived: reloadFields,
                  onPersonRefused: reloadPeople,
                  ...(lockOpts || {}),
                })
              }
              onRetry={(column) => retryCell(openRfi.id, column, { onArchived: reloadFields })}
              row={openViewRow}
              lastChange={v.lastChange}
              locks={live.locks}
              cellLock={cellLock}
              canTakeOver={allowSettings}
              onTakeOver={takeOverCell}
              lockEditing={cellLock.editing}
              announcement={announcement}
              internalPeople={tablePeople}
              personPicker={personPicker}
              onPeople={mergePeople}
              onDiscard={(column) => v.discardInternal(openRfi.id, column.key)}
              onDismiss={(column, items) => v.dismissSuggestions(openPlacement?.row ?? openListedRow ?? { id: openRfi.id }, column, items)}
            />
          ) : null
        }
      />
      {editorUsed ? (
        <Suspense fallback={null}>
          <FiltersSheet
            open={sheet.open}
            onOpenChange={(open) => {
              if (!open) setSheet({ open: false, before: null }); // closing keeps the edit
            }}
            viewName={selectedView?.name}
            api={api}
            schema={schema}
            schemaError={schemaState.error}
            onRetrySchema={loadSchema}
            draft={draft}
            onDraftChange={(next) => selectedView && setDraft(selectedView.id, next)}
            tryBody={tryBody}
            canSave={canSave}
            saving={saving}
            saveErrors={sheet.open ? saveErrors : null}
            onSave={saveFilter}
            onSaveAs={openSaveAs}
            onCancel={cancelSheet}
          />
          <SaveViewDialog
            open={saveAsOpen}
            onOpenChange={setSaveAsOpen}
            view={selectedView}
            views={listing?.views}
            canShared={canShared}
            sharedReason={sharedReason}
            onSave={saveAs}
            internal={fieldSource?.internal}
            canInternal={can(project, "edit_internal")}
          />
        </Suspense>
      ) : null}
      {columnsPanel.key ? (
        <Suspense fallback={null}>
          <ColumnsPanel
            key={columnsPanel.key}
            open={columnsPanel.open}
            onClose={closeColumns}
            api={api}
            view={columnsView}
            fieldSource={fieldSource}
            fieldsFailed={fieldsFailed}
            onReloadFields={reloadFields}
            onSaved={handleColumnsSavedView}
            onChanged={handleColumnsSavedView}
            onToast={toast}
            onMore={openFullSettings}
            onOpenSetupFields={canOpenSetup ? openSetupFields : null}
            focusFallbacks={columnsFocusFallbacks}
            canSettings={allowSettings}
            canManageMembers={can(project, "manage_members")}
            onOpenArchived={canOpenSetup ? openSetupArchived : null}
            views={listing?.views}
            onInternalColumns={mergeInternalColumns}
          />
        </Suspense>
      ) : null}
      {/* While the sheet is open its own copy shows the messages (the modal hides this one). */}
      {leaveDialog}
      {openRfi ? null : <Toaster toasts={toasts} onDismiss={dismissToast} onHold={holdToast} />}
    </div>
  );
}
