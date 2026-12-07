import React, { useEffect, useMemo, useRef, useState } from "react";
import { ChevronRight, Plus, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { AppTitle } from "@/components/BrandMark";
import AdminEntry from "@/components/AdminEntry";
import { cn } from "@/lib/utils";
import { FILTER_THRESHOLD, filterEntries, pickerEntries, pickerHeading, pickerSummary } from "@/lib/projectPicker";

const TONE_DOT = {
  active: "bg-nya",
  setup: "bg-amber-500",
  archived: "bg-slate-400",
  unknown: "bg-slate-300",
};

function ProjectRow({ entry, onChoose }) {
  return (
    <li className="border-b border-nya-rule last:border-b-0">
      <button
        type="button"
        onClick={() => onChoose(entry.id)}
        className={cn(
          "group flex w-full items-center gap-4 px-5 py-4 text-left transition-colors duration-150 hover:bg-nya-wash/60 focus-visible:relative focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-nya-ink motion-reduce:transition-none sm:px-6",
          entry.archived && "bg-slate-50/70"
        )}
      >
        <span className="flex min-w-0 flex-1 flex-col gap-1 sm:flex-row sm:items-center sm:gap-4">
          <span
            className={cn(
              "min-w-0 flex-1 text-base font-semibold text-pretty break-words",
              entry.archived ? "text-slate-500" : "text-slate-900"
            )}
          >
            {entry.name}
          </span>
          <span className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 text-sm text-slate-600">
            {entry.lastOpened ? <span className="text-nya-ink">Last opened</span> : null}
            {entry.status ? (
              <span className="inline-flex items-center gap-1.5">
                <span className={cn("h-2 w-2 rounded-full", TONE_DOT[entry.tone])} aria-hidden="true" />
                {entry.status}
              </span>
            ) : null}
            {entry.role ? (
              <span>
                <span className="sr-only">Your role: </span>
                {entry.role}
              </span>
            ) : null}
          </span>
        </span>
        <ChevronRight
          className="h-4 w-4 shrink-0 text-slate-400 transition-transform duration-150 group-hover:translate-x-0.5 group-hover:text-nya-ink motion-reduce:transition-none"
          aria-hidden="true"
        />
      </button>
    </li>
  );
}

/**
 * "Choose a project": shown after a fresh sign-in, from the header's "All projects", and
 * whenever no project is selected (including when the user has none - the empty state).
 * `notice` is a one-shot message (e.g. the project that was open is no longer available).
 */
export default function ProjectPickerPage({ projects, lastProjectId, me, notice, onChoose, onNewProject, onOpenAdmin, onLogout }) {
  const [query, setQuery] = useState("");
  const entries = useMemo(() => pickerEntries(projects, lastProjectId), [projects, lastProjectId]);
  const shown = useMemo(() => filterEntries(entries, query), [entries, query]);
  const canCreate = !!onNewProject;
  const showFilter = entries.length > FILTER_THRESHOLD;
  const headingRef = useRef(null);

  useEffect(() => {
    const previous = document.title;
    document.title = "Choose a project · CA Document Manager";
    headingRef.current?.focus(); // reached from a project page: tell screen readers where they are
    return () => {
      document.title = previous;
    };
  }, []);

  return (
    <div className="min-h-dvh bg-nya-ground text-slate-900 selection:bg-nya-wash selection:text-nya-ink">
      <div className="flex w-full flex-col gap-4 px-4 py-4 lg:px-6">
        <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-3 rounded-2xl border border-slate-200 bg-white px-6 py-4 shadow-sm">
          <AppTitle />
          <div className="ml-auto flex items-center gap-3">
            <AdminEntry onOpen={onOpenAdmin} isAdmin={!!me?.isAdmin} />
            {me?.name ? <span className="hidden text-sm text-slate-600 md:inline">{me.name}</span> : null}
            <Button variant="outline" onClick={onLogout} className="shadow-sm">
              Sign out
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-3xl pb-12 pt-6 sm:pt-10">
          <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3 px-1">
            <div className="min-w-0">
              <h2 ref={headingRef} tabIndex={-1} className="text-2xl font-semibold tracking-tight focus:outline-none">{pickerHeading(entries)}</h2>
              <p className="mt-1 text-sm text-pretty text-slate-600">{pickerSummary(entries, { canCreate })}</p>
            </div>
            {canCreate && entries.length > 0 ? (
              <Button variant="outline" onClick={onNewProject}>
                <Plus aria-hidden="true" />
                New project
              </Button>
            ) : null}
          </div>

          {notice ? (
            <p role="status" className="mx-1 mt-5 rounded-md border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
              {notice.message}
            </p>
          ) : null}

          {showFilter ? (
            <div className="relative mt-6">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" aria-hidden="true" />
              <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                aria-label="Filter projects by name"
                placeholder="Filter by name"
                className="h-10 w-full rounded-md border border-nya-rule bg-white pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-500 focus-visible:outline-2 focus-visible:-outline-offset-1 focus-visible:outline-nya-ink"
              />
            </div>
          ) : null}

          <section
            aria-label="Projects"
            className="mt-4 border border-nya-rule border-t-4 border-t-nya bg-white shadow-[0_1px_2px_rgb(20_40_20/0.05)]"
          >
            {entries.length === 0 ? (
              <div className="flex flex-col items-start gap-4 px-6 py-8">
                <p className="max-w-prose text-sm text-pretty text-slate-600">
                  Each project brings in its RFIs from Autodesk Construction Cloud once an Admin has connected it.
                  Projects you're added to are listed here.
                </p>
                {canCreate ? (
                  <Button onClick={onNewProject} className="bg-nya-ink text-white hover:bg-nya-ink-hover">
                    <Plus aria-hidden="true" />
                    New project
                  </Button>
                ) : null}
              </div>
            ) : shown.length === 0 ? (
              <p className="px-6 py-8 text-sm text-slate-600" role="status">
                No project names match "{query.trim()}".
              </p>
            ) : (
              <ul>
                {shown.map((entry) => (
                  <ProjectRow key={entry.id} entry={entry} onChoose={onChoose} />
                ))}
              </ul>
            )}
          </section>
        </main>
      </div>
    </div>
  );
}
