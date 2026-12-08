import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { CircleAlert, Info, Loader, RefreshCw, Search, Upload, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  firmRefreshState, isAbortError, isMissingRoute, listFirmPeople, reviewFirmPeople, startFirmRefresh,
} from "@/lib/api";
import { fetchSettings } from "@/lib/admin";
import {
  FIRM_CHIPS, FIRM_FILTERS, REFRESH_RUNNING, REFRESH_SLOW, canBringBack, canExclude, canKeep,
  describeFirmError, entraText, filterFirmPeople, firmCounts, firmStatusText, onProjectsNote,
  projectCountText, projectLine, refreshBanner, reviewBannerText, reviewChanges, reviewedToast,
  selectedText, sourceText, suggestionText,
} from "@/lib/firmPeople";
import { cn } from "@/lib/utils";
import { ErrorLine, Loading } from "./parts";
import FirmPersonSheet from "./FirmPersonSheet";
import FirmImportDialog from "./FirmImportDialog";
import FirmAddDialog from "./FirmAddDialog";

const POLL_MS = 2000;
const POLL_CAP_MS = 120000;
const FILTER_LABEL = Object.fromEntries(FIRM_FILTERS.map((f) => [f.value, f.label]));
const BANNER_TONE = {
  error: "border-red-200 bg-red-50 text-red-900",
  warning: "border-amber-200 bg-amber-50 text-amber-950",
  note: "border-slate-200 bg-white text-slate-800",
};

function Banner({ tone, children, role }) {
  const Icon = tone === "note" ? Info : CircleAlert;
  return (
    <div role={role} className={cn("flex flex-wrap items-start gap-3 border px-4 py-3 text-sm", BANNER_TONE[tone] ?? BANNER_TONE.note)}>
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1 text-pretty">{children}</div>
    </div>
  );
}

const linkClass = "font-medium underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600";

/** Where a filter's rows went, for the polite message after a bulk review (U11). */
const MOVED_TO = { kept: "NYA staff", excluded: "Not NYA staff", new: "To review" };

/**
 * Admin portal "People" tab: the NYA list (people-directory Task 8b). Imported from Microsoft
 * Entra (daily refresh, "Refresh now") or the users file; Admins review new people once (Keep /
 * Not NYA staff, nothing applied automatically), set NYA statuses, names and initials in the
 * person sheet. Client-side filtering over one answer (2,000 people at most, plain rows). Ids are
 * keys only: never on screen.
 */
export default function FirmPeople({ api, me, toast, initialQuery = "", onOpenProjectSetup }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [oldServer, setOldServer] = useState(false);
  const [filter, setFilter] = useState(initialQuery ? "all" : null); // null = pick after the first load
  const [chips, setChips] = useState([]);
  const [query, setQuery] = useState(initialQuery);
  const [selected, setSelected] = useState(() => new Set());
  const [openId, setOpenId] = useState(null);
  const [dialog, setDialog] = useState(null); // "import" | "add"
  const [busy, setBusy] = useState(false);
  const [refreshing, setRefreshing] = useState({ state: "idle" }); // idle | running | slow
  const [announce, setAnnounce] = useState("");
  const [envRoles, setEnvRoles] = useState({ admins: [], principals: [] });
  const headingRef = useRef(null);
  const tableRef = useRef(null);
  const focusAfter = useRef(null);
  const ctrlRef = useRef(null);
  const pollRef = useRef(null);

  const load = useCallback(() => {
    ctrlRef.current?.abort();
    const ctrl = new AbortController();
    ctrlRef.current = ctrl;
    return listFirmPeople(api, { signal: ctrl.signal })
      .then((res) => {
        setData(res);
        setError(null);
        setFilter((f) => f ?? (res.people.some((p) => p.reviewState === "new") ? "review" : "staff"));
        return res;
      })
      .catch((e) => {
        if (isAbortError(e)) return null;
        if (isMissingRoute(e)) setOldServer(true);
        else setError(e);
        return null;
      });
  }, [api]);

  useEffect(() => {
    load();
    return () => ctrlRef.current?.abort();
  }, [load]);

  // the env firm roles, for the Left NYA confirm ("Also remove them from FIRM_ADMINS"); optional
  useEffect(() => {
    const ctrl = new AbortController();
    fetchSettings(api, { signal: ctrl.signal })
      .then((s) => setEnvRoles({ admins: s?.firmAdmins || [], principals: s?.firmPrincipals || [] }))
      .catch(() => {});
    return () => ctrl.abort();
  }, [api]);

  useEffect(() => () => clearTimeout(pollRef.current), []);

  const people = useMemo(() => data?.people || [], [data]);
  const counts = useMemo(() => firmCounts(people), [people]);
  const rows = useMemo(() => filterFirmPeople(people, { filter: filter || "all", chips, query }), [people, filter, chips, query]);
  const chosen = useMemo(() => people.filter((p) => selected.has(p.id)), [people, selected]);
  const open = people.find((p) => p.id === openId) || null;
  const refresh = data?.refresh;
  const source = data?.source || "off";
  const domains = data?.domains || [];
  const running = refreshing.state !== "idle" || !!refresh?.running;

  // focus after the sheet closes or rows leave the filter: the remembered element, else the heading
  useEffect(() => {
    const target = focusAfter.current;
    if (!target || openId) return;
    focusAfter.current = null;
    const el = target === "heading" ? headingRef.current : [...(tableRef.current?.querySelectorAll("[data-person]") || [])].find((b) => b.dataset.person === target);
    (el || headingRef.current)?.focus();
  }, [openId, rows]);

  // ------------------------------------------------------------------ refresh now

  const poll = useCallback((startedAt) => {
    const schedule = () => {
      pollRef.current = setTimeout(async () => {
        try {
          const state = await firmRefreshState(api);
          if (state?.running) {
            if (Date.now() - startedAt >= POLL_CAP_MS) {
              setRefreshing({ state: "slow" });
              setAnnounce(REFRESH_SLOW);
              return;
            }
            schedule();
            return;
          }
          setRefreshing({ state: "idle" });
          const res = await load();
          if (res) setAnnounce(state?.lastStatus === "error" ? "The refresh didn't finish." : "The NYA list is up to date.");
        } catch {
          setRefreshing({ state: "idle" });
        }
      }, POLL_MS);
    };
    schedule();
  }, [api, load]);

  const refreshNow = async () => {
    if (running) return;
    setRefreshing({ state: "running" });
    setAnnounce(REFRESH_RUNNING);
    try {
      await startFirmRefresh(api);
      poll(Date.now());
    } catch (e) {
      setRefreshing({ state: "idle" });
      if (e?.body?.error === "refresh_running") {
        setRefreshing({ state: "running" });
        poll(Date.now());
      }
      toast(describeFirmError(e, "Couldn't start the refresh. Please try again."), e?.body?.error === "refresh_running" ? "info" : "error");
    }
  };

  const checkAgain = () => {
    setRefreshing({ state: "running" });
    setAnnounce(REFRESH_RUNNING);
    poll(Date.now() - POLL_CAP_MS + POLL_MS * 3);
  };

  // ------------------------------------------------------------------ selection and bulk

  const toggle = (id, on) => setSelected((s) => {
    const next = new Set(s);
    if (on) next.add(id);
    else next.delete(id);
    return next;
  });
  const shownSelected = rows.filter((p) => selected.has(p.id)).length;
  const allState = rows.length && shownSelected === rows.length ? true : shownSelected ? "indeterminate" : false;
  const selectAllShown = (on) => setSelected((s) => {
    const next = new Set(s);
    for (const p of rows) {
      if (on) next.add(p.id);
      else next.delete(p.id);
    }
    return next;
  });
  const suggested = rows.filter((p) => p.suggestion && p.reviewState === "new");

  const bulk = async (state) => {
    const changes = reviewChanges(chosen, state);
    if (!changes.length) return;
    const ids = new Set(changes.map((c) => c.id));
    const firstIdx = rows.findIndex((p) => ids.has(p.id));
    const next = rows.slice(firstIdx + 1).find((p) => !ids.has(p.id)) || rows.slice(0, firstIdx).reverse().find((p) => !ids.has(p.id));
    setBusy(true);
    try {
      const res = await reviewFirmPeople(api, changes);
      const byId = new Map((res?.people || []).map((p) => [p.id, p]));
      setData((d) => (d ? { ...d, people: d.people.map((p) => byId.get(p.id) || p) } : d));
      setSelected(new Set());
      const moved = filter !== "all" && filter !== MOVED_TO[state];
      focusAfter.current = moved ? (next?.id || "heading") : null;
      const where = `They're under ${MOVED_TO[state]}.`;
      setAnnounce(`${reviewedToast(state, changes.length)} ${where}`);
      toast(reviewedToast(state, changes.length), "success");
    } catch (e) {
      if (e?.body?.error === "stale_person") {
        await load();
        setSelected(new Set());
      }
      toast(describeFirmError(e, "Couldn't save the review. Please try again.", people), "error");
    } finally {
      setBusy(false);
    }
  };

  const saved = (person) => setData((d) => (d ? { ...d, people: d.people.map((p) => (p.id === person.id ? person : p)) } : d));
  const closeSheet = () => {
    focusAfter.current = openId;
    setOpenId(null);
  };

  // ------------------------------------------------------------------ render

  if (oldServer) {
    return <Banner tone="note">The NYA list is being updated. Reload in a minute.</Banner>;
  }
  if (error && !data) return <ErrorLine message={describeFirmError(error, "Couldn't load the NYA list.")} onRetry={load} />;
  if (!data) return <Loading label="Loading the NYA list…" />;

  const banner = refreshBanner(source, refresh);
  const keepN = chosen.filter(canKeep).length;
  const excludeN = chosen.filter(canExclude).length;
  const backN = chosen.filter(canBringBack).length;
  const blockedNote = onProjectsNote(chosen);
  const toggleChip = (c) => setChips((cs) => (cs.includes(c) ? cs.filter((x) => x !== c) : [...cs, c]));

  return (
    <div className="flex flex-col gap-4">
      <p className="sr-only" role="status" aria-live="polite">{announce}</p>

      <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="flex min-w-0 flex-col gap-1">
          <h3 ref={headingRef} tabIndex={-1} className="text-lg font-semibold tracking-tight text-slate-900 focus:outline-none">NYA people</h3>
          <p className="flex flex-wrap items-center gap-x-2 text-sm text-slate-600" data-testid="firm-source">
            <span>{sourceText(source, refresh)}</span>
            {source === "graph" ? (
              <>
                <span aria-hidden="true">·</span>
                <button
                  type="button"
                  onClick={refreshNow}
                  aria-disabled={running || undefined}
                  aria-busy={running || undefined}
                  className={cn(linkClass, "inline-flex items-center gap-1 text-sky-800", running && "cursor-default text-slate-500 no-underline")}
                >
                  {running ? <Loader className="h-3.5 w-3.5 motion-safe:animate-spin" aria-hidden="true" /> : <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />}
                  {running ? (refresh?.running && refreshing.state === "idle" ? "A refresh is running" : "Refreshing…") : "Refresh now"}
                </button>
              </>
            ) : null}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" size="sm" onClick={() => setDialog("add")}>
            <UserPlus aria-hidden="true" />
            Add a person
          </Button>
          <Button variant="secondary" size="sm" onClick={() => setDialog("import")}>
            <Upload aria-hidden="true" />
            Upload users file
          </Button>
        </div>
      </div>

      {refreshing.state === "slow" ? (
        <Banner tone="note">
          {REFRESH_SLOW}{" "}
          <button type="button" className={linkClass} onClick={checkAgain}>Check again</button>
        </Banner>
      ) : null}
      {banner ? (
        <Banner tone={banner.tone} role={banner.tone === "error" ? "alert" : undefined}>
          {banner.text}
          {banner.filter ? (
            <>
              {" "}
              <button type="button" className={linkClass} onClick={() => { setFilter("all"); setChips([banner.filter]); }}>Show them</button>
            </>
          ) : null}
        </Banner>
      ) : null}
      {error ? <ErrorLine message={`${describeFirmError(error, "Couldn't reload the NYA list.")} Showing the last answer.`} onRetry={load} /> : null}
      {counts.review > 0 && filter !== "review" ? (
        <Banner tone="warning">
          {reviewBannerText(counts.review)}{" "}
          <button type="button" className={linkClass} onClick={() => { setFilter("review"); setChips([]); }}>Review them</button>
        </Banner>
      ) : null}

      <div className="flex flex-col gap-3 border border-nya-rule bg-white p-3 sm:p-4">
        <div className="flex flex-wrap items-center gap-3">
          <div role="group" aria-label="Show" className="inline-flex flex-wrap rounded-lg border border-slate-200 bg-slate-50 p-0.5">
            {FIRM_FILTERS.map((f) => (
              <button
                key={f.value}
                type="button"
                aria-pressed={filter === f.value}
                onClick={() => setFilter(f.value)}
                className={cn(
                  "rounded-md px-3 py-1 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600",
                  filter === f.value ? "bg-white text-slate-900 shadow-sm ring-1 ring-slate-200" : "text-slate-600 hover:text-slate-900"
                )}
              >
                {f.label} <span className="tabular-nums text-slate-500">{counts[f.value]}</span>
              </button>
            ))}
          </div>
          <div className="relative min-w-[14rem] flex-1 sm:max-w-xs">
            <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
            <Input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Name, initials, email, job title"
              aria-label="Search the NYA list"
              className="h-8 bg-white pl-7"
            />
          </div>
        </div>
        <div role="group" aria-label="Only people with" className="flex flex-wrap gap-2">
          {FIRM_CHIPS.filter((c) => counts.chips[c.value] > 0 || chips.includes(c.value)).map((c) => (
            <button
              key={c.value}
              type="button"
              aria-pressed={chips.includes(c.value)}
              onClick={() => toggleChip(c.value)}
              className={cn(
                "rounded-full border px-3 py-0.5 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600",
                chips.includes(c.value) ? "border-nya-ink bg-nya-wash text-nya-ink" : "border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              )}
            >
              {c.label} <span className="tabular-nums text-slate-500">{counts.chips[c.value]}</span>
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3" data-testid="bulk-bar">
          <p className="mr-1 text-sm font-medium tabular-nums text-slate-800" aria-live="polite">{selectedText(chosen.length)}</p>
          {filter === "review" && suggested.length ? (
            <Button size="sm" variant="outline" onClick={() => setSelected(new Set(suggested.map((p) => p.id)))}>
              {`Select suggested (${suggested.length})`}
            </Button>
          ) : null}
          {chosen.length ? (
            <>
              {keepN ? <Button size="sm" onClick={() => bulk("kept")} disabled={busy}>{`Keep in the NYA list (${keepN})`}</Button> : null}
              {excludeN ? <Button size="sm" variant="outline" onClick={() => bulk("excluded")} disabled={busy}>{`Not NYA staff (${excludeN})`}</Button> : null}
              {backN ? <Button size="sm" variant="outline" onClick={() => bulk("new")} disabled={busy}>{`Bring back to review (${backN})`}</Button> : null}
              <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())} disabled={busy}>Clear selection</Button>
            </>
          ) : (
            <p className="text-sm text-slate-600">Select people to keep them in the NYA list or mark them not NYA staff. Nothing changes on its own.</p>
          )}
        </div>
        {blockedNote ? <p className="text-xs text-slate-700">{blockedNote}</p> : null}
      </div>

      {rows.length === 0 ? (
        <p className="border border-dashed border-slate-300 bg-white px-6 py-8 text-center text-sm text-slate-600">
          {query || chips.length
            ? "Nobody here matches. Clear the search or the filters."
            : filter === "review"
              ? "Nobody is waiting for review. New people from Microsoft Entra show up here."
              : `Nobody under ${FILTER_LABEL[filter] ?? "this filter"} yet.`}
        </p>
      ) : (
        <div className="overflow-x-auto border border-nya-rule bg-white" ref={tableRef}>
          <table className="w-full text-left text-sm">
            <caption className="sr-only">{`NYA people: ${FILTER_LABEL[filter] ?? "All"}`}</caption>
            <thead className="bg-slate-50 text-xs text-slate-600">
              <tr>
                <th scope="col" className="w-10 px-4 py-2">
                  <Checkbox checked={allState} onCheckedChange={(v) => selectAllShown(v === true)} aria-label="Select all shown" />
                </th>
                <th scope="col" className="px-3 py-2 font-medium">Name</th>
                <th scope="col" className="px-3 py-2 font-medium">Initials</th>
                <th scope="col" className="px-3 py-2 font-medium">Email</th>
                <th scope="col" className="px-3 py-2 font-medium">Job title · Department</th>
                <th scope="col" className="px-3 py-2 font-medium">Projects</th>
                <th scope="col" className="px-3 py-2 font-medium">Status</th>
                <th scope="col" className="px-3 py-2 font-medium">Entra</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => {
                const reason = p.reviewState === "new" ? suggestionText(p, domains) : "";
                const name = p.name || "Unnamed person";
                const projects = projectCountText(p);
                return (
                  <tr key={p.id} className={cn("border-t border-slate-100 align-top", selected.has(p.id) && "bg-nya-wash/40")}>
                    <td className="px-4 py-2.5">
                      <Checkbox checked={selected.has(p.id)} onCheckedChange={(v) => toggle(p.id, v === true)} aria-label={`Select ${name}`} />
                    </td>
                    <td className="px-3 py-2.5">
                      <Button variant="link" data-person={p.id} className="h-auto p-0 text-left text-sm font-medium text-slate-900" aria-label={`Open ${name}`} onClick={() => setOpenId(p.id)}>
                        {name}
                      </Button>
                      {p.nameOverride ? <span className="ml-2 text-xs text-slate-500">edited</span> : null}
                      {p.linkCheck ? <span className="ml-2 rounded border border-amber-200 bg-amber-50 px-1.5 py-px text-xs text-amber-900">Check: same person?</span> : null}
                      {reason ? <p className="text-xs text-slate-600">{reason}</p> : null}
                    </td>
                    <td className="px-3 py-2.5 font-medium tabular-nums text-slate-800">{p.initials || <span className="font-normal text-slate-500">None</span>}</td>
                    <td className="max-w-[16rem] truncate px-3 py-2.5 text-slate-700" title={p.upn || p.email || undefined}>{p.upn || p.email}</td>
                    <td className="px-3 py-2.5 text-slate-600">{[p.jobTitle, p.department].filter(Boolean).join(" · ")}</td>
                    <td className="px-3 py-2.5 text-slate-700" title={(p.projects || []).map(projectLine).join("\n") || undefined}>{projects || <span className="text-slate-500">None</span>}</td>
                    <td className="px-3 py-2.5 text-slate-800">{firmStatusText(p.firmStatus)}</td>
                    <td className="px-3 py-2.5 text-slate-700">{entraText(p)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <FirmPersonSheet
        api={api}
        person={open}
        people={people}
        me={me}
        domains={domains}
        envRoles={envRoles}
        onClose={closeSheet}
        onSaved={saved}
        onStale={load}
        onOpenProjectSetup={onOpenProjectSetup}
      />
      {dialog === "import" ? <FirmImportDialog
        open
        onOpenChange={(v) => setDialog(v ? "import" : null)}
        api={api}
        onImported={(message) => { toast(message, "success"); load(); setFilter("review"); }}
      /> : null}
      {dialog === "add" ? <FirmAddDialog
        open
        onOpenChange={(v) => setDialog(v ? "add" : null)}
        api={api}
        onAdded={(person) => {
          toast(`${person?.name || "They"} added to the NYA list.`, "success");
          load();
        }}
      /> : null}
    </div>
  );
}
