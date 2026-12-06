import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardHeader, CardContent } from "@/components/ui/card";
import { AlertTriangle, ChevronLeft, ChevronRight, CloudOff, Columns3, Eye, LayoutList, RefreshCw, Wrench } from "lucide-react";
import FiltersPanel from "@/components/filters/FiltersPanel";
import RFITable from "@/components/RFITable";
import ExportButton from "@/components/ExportButton";
import ConfigTab from "@/components/ConfigTab";
import ReviewPanel from "@/components/ReviewPanel";
import RFIDetailPanel from "@/components/RFIDetailPanel";
import SyncStatus from "@/components/SyncStatus";
import ProjectSwitcher from "@/components/ProjectSwitcher";
import FindRfi from "@/components/FindRfi";
import GroupSwitch from "@/components/GroupSwitch";
import { AppTitle } from "@/components/BrandMark";
import Toaster from "@/components/Toaster";
import { toastMsByKind, useToast } from "@/hooks/useToast";
import { Badge } from "@/components/Badges";
import { getDefaultIncrementConfig } from "@/lib/fieldDefaults";
import { loadFieldSource, readCachedFieldSource, sourceColumns, unnamedFieldsWarning } from "@/lib/fieldCatalog";
import { EMPTY_LOOKUPS, normalizeLookups, readCachedLookups, saveCachedLookups } from "@/lib/lookups";
import { formatDateTime } from "@/lib/dates";
import { activeFlagDefs, filterByFlags, flagChip, flagCounts, toggleFlag } from "@/lib/flags";
import { AuthError, ForbiddenError, NotFoundError, TimeoutError, unavailableText, viewPath } from "@/lib/api";
import { projectKey } from "@/lib/viewCache";
import { can, isProjectGoneError } from "@/lib/projects";
import { useView } from "@/hooks/useView";
import { findPlacement } from "@/lib/rfiDetail";
import { readRfiParam, writeRfiParam } from "@/lib/findRfi";
import { REVIEW_HEADING_ID } from "@/lib/focus";
import { DEFAULT_INCREMENT, toIncrement } from "@/lib/increments";
import { clientErrors, emptyCondition } from "@/lib/conditions";
import { describeSetupError } from "@/lib/setup";
import { exportGroupOf, groupFromUrl, searchWithGroup } from "@/lib/viewGroups";
import { buildNotices, isDisconnectedWarning } from "@/lib/notices";
import { readUiFlag, writeUiFlag } from "@/lib/uiPrefs";
import NoticeLine from "@/components/NoticeLine";
import { emptyViewsText, showEmptyViews } from "@/lib/emptyViews";
import { initialEditSheet, withoutEditParam } from "@/lib/editLink";
import {
  columnKeys,
  isConditionsMode,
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
  withView,
} from "@/lib/views";

// Conditions mode only: loaded on first Edit / Save as, so legacy pages never download them.
const FiltersSheet = lazy(() => import("@/components/filters/FiltersSheet"));
const SaveViewDialog = lazy(() => import("@/components/SaveViewDialog"));
// Loaded on the first "Table columns" click.
const ColumnsPanel = lazy(() => import("@/components/ColumnsPanel"));

const CONFIG_TIMEOUT_MS = 8000;
const PAGE_CANVAS_COLOR = "#f7f9fc"; // document background behind the page (overscroll areas)

const isIncrementView = (name) => /^INC \d+$/.test(name || "");

// /views 404 (a server without saved views): remembered as legacy so the next visit starts there.
const LEGACY_LISTING = { mode: "legacy", canCreateShared: false, views: [] };
const SCHEMA_FAILED = "Couldn't load the fields — please try again.";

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
  if (err.status === 503) return unavailableText(err);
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
  onShowProjects,
  onOpenSetup,
  onOpenHighlights,
  onNewProject,
  onProjectGone,
  onLogout,
  initialNotice,
  initialEdit = null,
  onInitialEditDone,
}) {
  const projectId = project.id;
  const isSetup = project.status === "setup";
  const allowDecide = can(project, "decide");
  const allowExport = can(project, "export");
  const allowSettings = can(project, "edit_settings");
  const allowFullSync = can(project, "connect");

  const { toasts, toast, dismissToast } = useToast({ initialNotice, durationMs: toastMsByKind });

  // Saved views: the View picker replaces the Increment select only when GET /views says the
  // project is in conditions mode. Cached listing first; legacy, shadow, 404 or any error ->
  // today's INC flow.
  const [listing, setListing] = useState(() => readCachedViews(projectId));
  const conditions = isConditionsMode(listing);
  // The listing came from the server this visit (not the cached copy): the "No views yet"
  // state waits for it, so a stale cache never flashes it.
  const [listingFresh, setListingFresh] = useState(false);

  const v = useView(api, { projectId, onToast: toast, byId: conditions });
  const { load } = v;

  const viewsReqRef = useRef(0);
  const reloadViews = useCallback(() => {
    const req = ++viewsReqRef.current;
    api.get("/views?kind=rfi", { timeoutMs: CONFIG_TIMEOUT_MS }).then(
      (raw) => {
        if (req === viewsReqRef.current) {
          setListing(normalizeViews(raw));
          setListingFresh(true);
        }
      },
      (e) => {
        if (req === viewsReqRef.current) setListing(e instanceof NotFoundError ? LEGACY_LISTING : null);
      }
    );
  }, [api]);
  useEffect(() => {
    if (!isSetup) reloadViews();
    return () => {
      viewsReqRef.current += 1; // drop a reply that lands after unmount
    };
  }, [reloadViews, isSetup]);
  useEffect(() => {
    if (listing) saveCachedViews(projectId, listing);
  }, [listing, projectId]);

  // 404/403 on a view: the project went away mid-session; App reloads the list and moves on.
  // In conditions mode a 404 is the view (deleted meanwhile): reload the listing instead; if
  // the project itself is gone, /views fails too and the INC flow reports it.
  useEffect(() => {
    if (!isProjectGoneError(v.error)) return;
    if (conditions && v.error instanceof NotFoundError) reloadViews();
    else onProjectGone?.(projectId);
  }, [v.error, onProjectGone, projectId, conditions, reloadViews]);

  const [showSidebar, setShowSidebar] = useState(true);
  // `?edit=views` (or the setup page's "Edit views") opens the views editor once, with edit_rules.
  const [showConfig, setShowConfig] = useState(
    () =>
      initialEditSheet({
        search: window.location.search,
        initialEdit,
        canEditRules: can(project, "edit_rules"),
        conditions: listing ? isConditionsMode(listing) : true,
      }) === "views"
  );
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
    openSeqRef.current += 1;
    setOpenRfi({ id: row.id, row, list: Array.isArray(list) ? list : [row], seq: openSeqRef.current });
  }, []);
  // Opened by its number (Find RFI or the ?rfi= link): any stored RFI, in this view or not;
  // the number stays in the URL while it is open, so the link can be shared.
  // The link is searched once: cleared when that search answers (no re-search when the box
  // remounts after Table columns); a link that opened nothing leaves the URL.
  const [initialRfi, setInitialRfi] = useState(() => readRfiParam(window.location.search));
  const initialRfiDone = useCallback((opened) => {
    setInitialRfi("");
    if (!opened) writeRfiParam("");
  }, []);
  const findProjectGone = useCallback(() => onProjectGone?.(projectId), [onProjectGone, projectId]);
  const openFound = useCallback((found) => {
    if (!found?.id) return;
    openSeqRef.current += 1;
    const row = { id: found.id, customIdentifier: found.number, title: found.title };
    setOpenRfi({ id: found.id, row, list: [row], seq: openSeqRef.current, byNumber: true });
    writeRfiParam(found.number);
  }, []);
  const closeDetail = useCallback(() => {
    setOpenRfi(null);
    writeRfiParam("");
  }, []);
  // another project (App keys this page by project) does not inherit the link
  useEffect(() => () => writeRfiParam(""), []);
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
  const [allConfigs, setAllConfigs] = useState(() => readCachedConfigs(projectId) || {});
  const [filters, setFilters] = useState(() => ({
    // Conditions mode: the box starts empty and narrows the view's saved search.
    searchText: isConditionsMode(readCachedViews(projectId))
      ? ""
      : configFor(readCachedConfigs(projectId), DEFAULT_INCREMENT).searchTerm || "",
    increment: DEFAULT_INCREMENT,
  }));

  const filtersRef = useRef(filters);
  const loadedKeyRef = useRef(""); // viewLoadKey of the saved-view rows last asked for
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
        // Unchanged names (the usual case): keep the same object, so the table's columns and
        // cells are not rebuilt and force-refreshed on every open.
        const nextText = JSON.stringify(next);
        setLookups((prev) => (JSON.stringify(prev) === nextText ? prev : next));
        saveCachedLookups(projectId, next);
      })
      .catch(() => {}); // cached names (or "Unknown user") still show
    return () => {
      cancelled = true;
    };
  }, [api, projectId]);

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

  // First paint: start the view at once (cached configs if any), then fetch the saved configs
  // and reload only if they differ from what we used.
  // A project still in setup has no views yet: nothing to load.
  useEffect(() => {
    // Conditions mode loads saved views instead (below); nothing of the INC flow runs.
    if (isSetup || conditions) return undefined;
    loadedKeyRef.current = ""; // back from conditions mode: the next view load is a fresh one

    // Filters were initialised from the same cache (useState initialiser); setting them again
    // matters only when the page started in conditions mode (empty search box).
    const cached = readCachedConfigs(projectId);
    if (cached) openIncrement(DEFAULT_INCREMENT, cached);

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
    };
  }, [api, projectId, isSetup, conditions, openIncrement]);

  // ------------------------------------------------------------------ saved views (conditions)

  const [viewId, setViewId] = useState(null);
  // The shown group (conditions mode): from the URL's ?show= (links share it), else "With NYA
  // now"; per user, never saved into the view nor remembered per view.
  const [group, setGroup] = useState(() => groupFromUrl(window.location.search));
  const groupRef = useRef(group);
  const selectedView = useMemo(
    () => (conditions && viewId ? listing.views.find((x) => x.id === viewId) ?? null : null),
    [conditions, listing, viewId]
  );
  const viewGroups = useMemo(() => (conditions ? pickerGroups(listing) : null), [conditions, listing]);
  // Table and export columns: the view's saved columns, else the increment's fields.
  const tableFields = useMemo(
    () => sourceColumns((conditions ? selectedView?.columns : activeConfig.fields) || [], fieldSource),
    [conditions, selectedView, activeConfig.fields, fieldSource]
  );

  // Open the rows of `view` with its saved columns; a switch empties the search box.
  const openView = useCallback(
    (view, switching) => {
      const keys = columnKeys(view.columns);
      loadedKeyRef.current = viewLoadKey(view, keys);
      setViewId(view.id);
      rememberView(projectId, view.id);
      writeViewToUrl(view.id);
      if (switching) setFilters((f) => ({ ...f, searchText: "" }));
      load(view.id, switching ? "" : filtersRef.current.searchText, keys, groupRef.current);
    },
    [load, projectId]
  );

  const handleGroupChange = (key) => {
    if (key === groupRef.current) return;
    groupRef.current = key;
    setGroup(key);
    writeGroupToUrl(key);
    if (selectedView) openView(selectedView, false);
  };

  // Pick the view (URL, remembered, first shared, first of mine) whenever the listing changes,
  // and reload its rows when a save changed it.
  const syncSelection = useCallback(() => {
    const id = selectedViewFromUrl(listing, window.location.search, viewId ?? readRememberedView(projectId));
    const view = id ? listing.views.find((x) => x.id === id) : null;
    if (!view) {
      loadedKeyRef.current = "";
      setViewId(null);
      return;
    }
    const keys = columnKeys(view.columns);
    if (viewLoadKey(view, keys) !== loadedKeyRef.current) openView(view, view.id !== viewId);
  }, [listing, viewId, projectId, openView]);
  useEffect(() => {
    if (conditions && !isSetup) syncSelection();
  }, [conditions, isSetup, syncSelection]);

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
    api.get("/conditions/schema?kind=rfi", { timeoutMs: CONFIG_TIMEOUT_MS }).then(
      (schema) => setSchemaState({ schema, error: null }),
      (e) => setSchemaState({ schema: null, error: describeSetupError(e, SCHEMA_FAILED) })
    );
  }, [api]);
  const schema = schemaState.schema;

  const summary = useMemo(() => viewSummary(selectedView, { draft, schema }), [selectedView, draft, schema]);
  const canSave = !!selectedView?.canEdit && summary.dirty;
  // The collapsed filter bar: only the search text is an active filter; unsaved view edits
  // are shown apart (a dot), never counted.
  const activeCount = useMemo(() => (filters.searchText.trim() ? 1 : 0), [filters.searchText]);
  const unsaved = useMemo(() => !!conditions && summary.dirty, [conditions, summary.dirty]);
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
    if (!draft) setDraft(selectedView.id, selectedView.filter ?? emptyCondition());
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
    return { kind: "rfi", target: "filter", condition: draft, viewId: selectedView.id };
  }, [schema, draft, selectedView]);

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
  const saveAs = async ({ name, visibility }) => {
    const source = selectedView;
    try {
      const created = await api.post(
        "/views",
        saveAsBody(source, summary.dirty ? draft : null, { name, visibility }),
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
      toast(`${created?.name || name.trim()} saved.`, "info");
      return null;
    } catch (e) {
      return saveViewErrorText(e);
    }
  };

  const handleIncrementChange = (inc) => openIncrement(inc, allConfigs);

  const handleSearch = () => {
    if (conditions) {
      if (selectedView) openView(selectedView, false);
      return;
    }
    load(filters.increment, filters.searchText, fieldKeysOf(activeConfig));
  };

  // "Table columns": the side panel for the view / increment open in the table. A fresh `key`
  // per open restarts its draft; it stays mounted after closing (close animation, focus return).
  const [columnsPanel, setColumnsPanel] = useState({ open: false, key: 0 });
  const openColumns = () => setColumnsPanel((p) => ({ open: true, key: p.key + 1 }));
  const closeColumns = useCallback(() => setColumnsPanel((p) => ({ ...p, open: false })), []);
  const columnsButtonRef = useRef(null);
  const columnsFocusFallbacks = useCallback(() => [columnsButtonRef.current], []);
  // Legacy save: apply the configs and reload the increment with its new columns, keeping
  // whatever is in the search box.
  const handleColumnsSavedIncrement = (updatedConfigs) => {
    setAllConfigs(updatedConfigs);
    writeCachedConfigs(projectId, updatedConfigs);
    const inc = filtersRef.current.increment;
    load(inc, filtersRef.current.searchText, fieldKeysOf(configFor(updatedConfigs, inc)));
  };
  // Conditions: the returned view replaces the listed one; its new version reloads the rows.
  const handleColumnsSavedView = (view) => setListing((l) => withView(l, view));
  const openFullSettings = () => {
    closeColumns();
    setShowConfig(true);
  };
  const canOpenSetup = !!onOpenSetup && can(project, "manage_members");
  // Project setup scrolled to Fields (the setup page owns the `fields` anchor).
  const openSetupFields = () => {
    const { pathname, search } = window.location;
    window.history.replaceState({}, "", `${pathname}${search}#fields`);
    onOpenSetup();
  };

  const handleConfigSave = (updatedConfigs) => {
    if (conditions) {
      // The Views tab saves views itself; take the server's copies.
      reloadViews();
      setShowConfig(false);
      return;
    }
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
  // Conditions mode names the view by its name (v.view is its id, never shown); a view with a
  // review pile plays the increment's part (review panel, Accept/Reject).
  const shownView = conditions ? selectedView?.name || data?.view || "" : data?.view || v.view || filters.increment;
  const isInc = conditions ? !!data?.hasReview : isIncrementView(shownView);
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
  const openListedRow = useMemo(() => {
    if (!openRfi?.byNumber || !data) return null;
    const all = [...(data.items || []), ...(data.review || []), ...(data.rejected || [])];
    return all.find((r) => r?.id === openRfi.id) || null;
  }, [openRfi, data]);
  const counts = data?.counts || {};
  const warnings = useMemo(() => data?.warnings || [], [data]);
  // The group switch shows when the server answers with groups (conditions mode); while another
  // group loads (no rows yet) it keeps the last counts so the control does not jump away.
  const [shownGroupCounts, setShownGroupCounts] = useState(null);
  const responseGroupCounts = conditions ? data?.groupCounts ?? null : null;
  if ((data || !conditions) && responseGroupCounts !== shownGroupCounts) setShownGroupCounts(responseGroupCounts);
  // Exports follow (and name) the group the rows came from; legacy rows have none.
  const exportGroup = exportGroupOf(responseGroupCounts, data, group);
  const historyUnread = Number(data?.coverage?.historyUnread ?? 0);
  const goneFromAcc = Number(data?.notices?.goneFromAcc ?? 0);
  const detailWaiting = Number(data?.notices?.detailWaiting ?? 0);
  const ungrouped = Number(data?.notices?.ungrouped ?? 0);
  const offline = v.fromCache && !!v.error;
  const canDecide = isInc && !!data && !v.fromCache;
  const newCount = (counts.new ?? 0) + (counts.updated ?? 0);
  const itemCount = counts.items ?? (data?.items || []).length;
  const reviewCount = (data?.review || []).length;
  const emptyMessage = conditions
    ? viewEmptyMessage({ hasReview: isInc, reviewCount, q: filters.searchText })
    : !isInc
      ? "No RFIs match this search. Try fewer words, or OR between alternatives."
      : reviewCount
        ? "No RFIs included yet. Check Needs review above."
        : "No RFIs in this increment yet.";
  const errorText = conditions ? viewLoadError(v.error, shownView) : describeLoadError(v.error, v.view || filters.increment);
  const loadingName = conditions ? shownView || "this view" : v.view || filters.increment;
  // Orange flags: chips per active rule (with counts) filter the table to flagged rows.
  const flagDefs = useMemo(() => data?.flagDefs || [], [data]);
  const activeFlags = useMemo(() => activeFlagDefs(flagDefs), [flagDefs]);
  const flagCountByKey = useMemo(() => flagCounts(data?.items, activeFlags), [data, activeFlags]);
  const shownFlags = useMemo(
    () => selectedFlags.filter((k) => activeFlags.some((d) => d.key === k)),
    [selectedFlags, activeFlags]
  );
  const tableRows = useMemo(() => filterByFlags(data?.items || [], shownFlags), [data, shownFlags]);
  // Loud, not silent: people who can name fields hear about ACC fields that have none.
  const unnamedWarning = allowSettings ? unnamedFieldsWarning(fieldSource?.catalog) : "";
  // ACC disconnected: one red banner with what to do (the server's warning says the same).
  const showAccBanner = project.connection?.connected === false || warnings.some(isDisconnectedWarning);
  // Every other notice on one quiet line, duplicates dropped.
  const notices = useMemo(
    () => buildNotices({ warnings, historyUnread, goneFromAcc, ungrouped, detailWaiting }),
    [warnings, historyUnread, goneFromAcc, ungrouped, detailWaiting]
  );

  const header = (
    <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white/80 px-6 py-4 shadow-sm backdrop-blur">
      <div className="flex min-w-0 items-center gap-3">
        <AppTitle />
        <span className="h-6 w-px shrink-0 bg-slate-200" aria-hidden="true" />
        <ProjectSwitcher
          projects={projects}
          projectId={projectId}
          onChange={onSelectProject}
          onShowAll={onShowProjects}
          onOpenSetup={onOpenSetup}
          onNewProject={onNewProject}
          isAdmin={!!me?.isAdmin}
        />
      </div>

      <div className="flex flex-wrap items-center justify-end gap-3">
        {!isSetup && !showConfig ? (
          <FindRfi
            api={api}
            onOpen={openFound}
            initialNumber={initialRfi}
            onInitialDone={initialRfiDone}
            onProjectGone={findProjectGone}
          />
        ) : null}
        {allowSettings && !isSetup && !showConfig ? (
          <Button ref={columnsButtonRef} variant="outline" onClick={openColumns} aria-haspopup="dialog">
            <Columns3 className="h-4 w-4" aria-hidden="true" />
            Table columns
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
              onCancel={() => {
                if (conditions) reloadViews(); // a view may have been deleted meanwhile
                setShowConfig(false);
              }}
              viewsListing={listing}
              initialViewId={selectedView?.id ?? null}
              onOpenSetupFields={canOpenSetup ? openSetupFields : null}
              onViewsSaved={(view) => setListing((l) => withView(l, view))}
            />
          </div>
        </div>
        <Toaster toasts={toasts} onDismiss={dismissToast} />
      </div>
    );
  }

  if (showEmptyViews({ conditions, fresh: listingFresh, listing })) {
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
                  <p className="text-xs text-slate-500">Refine RFI results</p>
                </div>
                <div className="flex-1 overflow-y-auto p-4">
                  {conditions ? (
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
                  ) : (
                    <FiltersPanel
                      filters={filters}
                      setFilters={setFilters}
                      onIncrementChange={handleIncrementChange}
                      search={handleSearch}
                      loadingResults={v.loading}
                    />
                  )}
                </div>
              </div>
            ) : (
              // a mouse target only: the chevron above is the announced, focusable control
              <button
                type="button"
                tabIndex={-1}
                aria-hidden="true"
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
              </button>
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
            <NoticeLine notices={notices} />

            <Card className="relative flex min-h-0 flex-1 flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
              {/* Thin progress bar: later loads keep the rows visible. */}
              {v.loading && data ? (
                <div className="absolute inset-x-0 top-0 z-10 h-0.5 animate-pulse bg-sky-500" role="progressbar" aria-label="Loading" />
              ) : null}

              <CardHeader className="flex flex-col gap-2 space-y-0 px-4 pb-2 pt-3">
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

                  <div className="flex flex-wrap items-center gap-2">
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
                        lookups={lookups}
                        meta={{ view: shownView, q: filters.searchText, viewId: data?.viewId ?? selectedView?.id, byId: conditions }}
                        group={exportGroup}
                        api={api}
                        onToast={toast}
                      />
                    ) : null}
                  </div>
                </div>
                {/* One row on wide screens: which RFIs, highlights, then sync state on the right. */}
                <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
                {shownGroupCounts ? (
                  <GroupSwitch value={group} counts={shownGroupCounts} onChange={handleGroupChange} />
                ) : null}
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
                <div className="min-w-0 sm:ml-auto">
                  <SyncStatus
                    sync={data?.sync}
                    refreshInfo={v.refreshInfo}
                    onSyncNow={v.syncNow}
                    canFullSync={allowFullSync}
                  />
                </div>
                </div>
              </CardHeader>

              {isInc && data && (data.review?.length || acceptedRows.length || data.rejected?.length) ? (
                <div className="max-h-[40%] min-h-0 shrink-0 px-4 pb-2">
                  <ReviewPanel
                    open={reviewOpen}
                    onOpenChange={changeReviewOpen}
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
                    emptyMessage={shownFlags.length ? "No highlighted RFIs in this view." : emptyMessage}
                    onOpenRfi={openDetail}
                  />
                ) : v.loading ? (
                  <SkeletonTable />
                ) : (
                  <div className="m-6 flex h-[calc(100%-3rem)] flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-10 text-center">
                    <p className="text-base font-medium text-slate-700">RFIs will appear here</p>
                    <p className="text-sm text-slate-500">
                      {conditions
                        ? viewGroups?.length
                          ? "Pick a view or run a search from Filters."
                          : "No views yet — save one from Filters, or ask your PM to share one."
                        : "Pick an increment or run a search from Filters."}
                    </p>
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
      />
      {conditions && editorUsed ? (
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
          />
        </Suspense>
      ) : null}
      {columnsPanel.key ? (
        <Suspense fallback={null}>
          <ColumnsPanel
            key={columnsPanel.key}
            open={columnsPanel.open}
            onClose={closeColumns}
            conditions={conditions}
            api={api}
            increment={filters.increment}
            initialConfigs={allConfigs}
            view={selectedView}
            fieldSource={fieldSource}
            fieldsFailed={fieldsFailed}
            onReloadFields={reloadFields}
            onSaved={conditions ? handleColumnsSavedView : handleColumnsSavedIncrement}
            onChanged={handleColumnsSavedView}
            onToast={toast}
            onMore={openFullSettings}
            onOpenSetupFields={canOpenSetup ? openSetupFields : null}
            focusFallbacks={columnsFocusFallbacks}
          />
        </Suspense>
      ) : null}
      {/* While the sheet is open its own copy shows the messages (the modal hides this one). */}
      {openRfi ? null : <Toaster toasts={toasts} onDismiss={dismissToast} />}
    </div>
  );
}
