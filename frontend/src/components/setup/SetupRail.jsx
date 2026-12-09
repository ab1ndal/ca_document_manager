import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Archive,
  CheckCircle2,
  Circle,
  Columns3,
  FileSpreadsheet,
  FileText,
  Files,
  Filter,
  Highlighter,
  LayoutList,
  Link2,
  ListChecks,
  Trash2,
  Users,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { goToSection } from "@/lib/focus";
import { describeSetupError, patchProjectStatus } from "@/lib/setup";
import {
  ACTIVATE_LABEL,
  CHECKLIST_TITLE,
  READY_TEXT,
  currentStep,
  progress,
  progressText,
  readyHint,
  readyToActivate,
} from "@/lib/setupChecklist";
import { ON_THIS_PAGE, SECTION_STATUS_WORDS, activeSection, groupSections, sectionStatuses } from "@/lib/setupRail";
import { UNKNOWN_SOURCE_TEXT } from "@/lib/sources";
import { cn } from "@/lib/utils";

// The rail's link target (`?page=setup#setup-checklist`): the rail's heading at lg and wider;
// below lg the bar's button carries it, and a link to it opens the sheet.
export const RAIL_TARGET = "setup-checklist";
const WIDE_QUERY = "(min-width: 1024px)"; // Tailwind's lg

function readHash() {
  try {
    return decodeURIComponent(window.location.hash.slice(1));
  } catch {
    return "";
  }
}

/** Whether the screen is lg or wider (the rail shows); true without matchMedia (old browser, tests). */
function useWide() {
  const query = () => (typeof window.matchMedia === "function" ? window.matchMedia(WIDE_QUERY) : null);
  const [wide, setWide] = useState(() => query()?.matches ?? true);
  useEffect(() => {
    const mq = query();
    if (!mq) return undefined;
    const onChange = () => setWide(mq.matches);
    onChange();
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);
  return wide;
}

const STATE_WORDS = { done: "done", todo: "to do", checking: "checking", unknown: "couldn't check" };
// The spy's band: the top 40% of the viewport (a section counts as "in view" once its top
// part is there).
const SPY_MARGIN = "0px 0px -60% 0px";

/** The step's marker: its number while open, a tick when done, a warning when it couldn't be checked. */
export function Marker({ n, state }) {
  if (state === "done") return <CheckCircle2 className="h-5 w-5 shrink-0 text-emerald-600" aria-hidden="true" />;
  if (state === "unknown") return <AlertTriangle className="h-5 w-5 shrink-0 p-px text-amber-600" aria-hidden="true" />;
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid h-5 w-5 shrink-0 place-items-center rounded-full border text-[11px] font-semibold tabular-nums",
        state === "checking" ? "border-slate-200 text-slate-400" : "border-slate-300 bg-white text-slate-700"
      )}
    >
      {n}
    </span>
  );
}

/** One compact step row: marker, title, one short status line; the whole row links to its section. */
export function Step({ n, step, current, onGo }) {
  return (
    <li>
      <a
        href={`#${step.target}`}
        aria-current={current ? "step" : undefined}
        onClick={(e) => {
          e.preventDefault();
          onGo(step.target);
        }}
        className={cn(
          "flex items-start gap-2.5 py-2 pl-3 pr-2 transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-sky-600 motion-reduce:transition-none",
          current && "bg-sky-50/70 shadow-[inset_2px_0_0_var(--color-sky-600)] hover:bg-sky-50"
        )}
      >
        <Marker n={n} state={step.state} />
        <span className="min-w-0 flex-1">
          <span
            className={cn(
              "block text-sm leading-5",
              current ? "font-medium text-slate-900" : step.state === "done" ? "text-slate-700" : step.state === "checking" ? "text-slate-500" : "text-slate-800"
            )}
          >
            {step.title}
            <span className="sr-only">{`, step ${n}, ${STATE_WORDS[step.state]}${step.optional ? ", optional" : ""}`}</span>
            {step.optional ? (
              <span aria-hidden="true" className="ml-1.5 text-xs font-normal text-slate-500">
                Optional
              </span>
            ) : null}
          </span>
          <span className={cn("mt-0.5 block whitespace-pre-line text-xs leading-4 text-pretty", step.state === "unknown" ? "text-amber-800" : "text-slate-500")}>
            {step.text}
          </span>
        </span>
      </a>
    </li>
  );
}

/** Thin progress bar over the required steps. */
function ProgressBar({ done, total, className }) {
  const pct = total ? Math.round((done / total) * 100) : 0;
  return (
    <div
      role="progressbar"
      aria-label="Setup progress"
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={done}
      aria-valuetext={`${done} of ${total} done`}
      className={cn("h-1 overflow-hidden rounded-full bg-slate-100", className)}
    >
      <div className="h-full rounded-full bg-sky-600 transition-[width] duration-200 ease-out motion-reduce:transition-none" style={{ width: `${pct}%` }} />
    </div>
  );
}

/**
 * The section in view (`aria-current="location"` in "On this page"): an IntersectionObserver
 * over the listed sections. `settled` changes when sections mount late (lazy parts, loads), so
 * they are observed too. Without IntersectionObserver (old browser, tests): no mark.
 */
function useScrollSpy(ids, settled) {
  const [active, setActive] = useState(null);
  const key = ids.join("|");
  useEffect(() => {
    if (typeof IntersectionObserver === "undefined" || !key) return undefined;
    const order = key.split("|");
    const visible = new Set();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          if (e.isIntersecting) visible.add(e.target.id);
          else visible.delete(e.target.id);
        }
        setActive((prev) => activeSection(order, visible, prev));
      },
      { rootMargin: SPY_MARGIN }
    );
    // Sections remount (per-kind tabs, loading -> ready): re-observe the element now holding
    // each id, so the mark never follows a detached node.
    const watched = new Map();
    const sync = () => {
      for (const id of order) {
        const el = document.getElementById(id);
        const was = watched.get(id);
        if (el === was) continue;
        if (was) {
          observer.unobserve(was);
          visible.delete(id);
        }
        if (el) {
          observer.observe(el);
          watched.set(id, el);
        } else {
          watched.delete(id);
        }
      }
    };
    sync();
    let frame = 0;
    const mutations =
      typeof MutationObserver === "undefined"
        ? null
        : new MutationObserver(() => {
            if (frame) return;
            frame = requestAnimationFrame(() => {
              frame = 0;
              sync();
            });
          });
    mutations?.observe(document.body, { childList: true, subtree: true });
    return () => {
      mutations?.disconnect();
      if (frame) cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [key, settled]);
  return active;
}

const SECTION_ICONS = {
  details: FileText,
  acc: Link2,
  "document-types": Files,
  people: Users,
  fields: Columns3,
  "archived-columns": Archive,
  "log-formats": FileSpreadsheet,
  views: LayoutList,
  rules: Filter,
  highlights: Highlighter,
  "project-status": Activity,
  "delete-project": Trash2,
};

/** A section's setup status: an icon with its words (never colour alone); nothing when unknown. */
function SectionStatus({ status }) {
  if (!status) return null;
  const words = <span className="sr-only">{`, ${SECTION_STATUS_WORDS[status]}`}</span>;
  if (status === "done") return <>{words}<CheckCircle2 aria-hidden="true" className="ml-auto h-3.5 w-3.5 shrink-0 text-emerald-600" /></>;
  if (status === "attention") return <>{words}<AlertTriangle aria-hidden="true" className="ml-auto h-3.5 w-3.5 shrink-0 text-amber-600" /></>;
  return <>{words}<Circle aria-hidden="true" className="ml-auto h-3 w-3 shrink-0 text-slate-500" strokeWidth={2.5} /></>;
}

/**
 * "On this page": the sections under short headings, each with its icon, the section in view
 * marked (`aria-current="location"`: tinted row, sky bar, bold), a setup status mark while
 * the checklist runs, and "Delete project" set apart in a muted danger tone.
 */
function SectionList({ sections, active, statuses, onGo }) {
  return (
    <div className="flex flex-col gap-3">
      {groupSections(sections).map((g) => (
        <div key={g.id} className={cn("flex flex-col gap-0.5", g.id === "project" && "border-t border-slate-200 pt-3")}>
          <h3 className="px-2 pb-0.5 text-[11px] font-medium tracking-wide text-slate-500">{g.label}</h3>
          <ul className="flex flex-col gap-px">
            {g.sections.map((s) => {
              const here = active === s.id;
              const danger = s.danger || s.id === "delete-project";
              const Icon = SECTION_ICONS[s.id] || FileText;
              return (
                <li key={s.id}>
                  <a
                    href={`#${s.id}`}
                    aria-current={here ? "location" : undefined}
                    onClick={(e) => {
                      e.preventDefault();
                      onGo(s.id);
                    }}
                    className={cn(
                      "group flex items-center gap-2 rounded-md px-2 py-1.5 text-sm leading-5 transition-colors focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-sky-600 motion-reduce:transition-none",
                      here
                        ? "bg-sky-50 font-medium text-slate-900 shadow-[inset_2px_0_0_var(--color-sky-600)]"
                        : danger
                          ? "text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                          : "text-slate-700 hover:bg-slate-50 hover:text-slate-900"
                    )}
                  >
                    <Icon
                      aria-hidden="true"
                      className={cn(
                        "h-4 w-4 shrink-0",
                        here ? "text-sky-700" : danger ? "text-rose-600" : "text-slate-500 group-hover:text-slate-700"
                      )}
                    />
                    <span className="min-w-0 flex-1 text-pretty">{s.label}</span>
                    <SectionStatus status={statuses[s.id]} />
                  </a>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </div>
  );
}

/** What the rail and the narrow screens' sheet show. */
function RailBody({ steps, activation, sections, active, warning, unknownSource, onGo, headingProps }) {
  const hintId = useId();
  const current = steps ? currentStep(steps) : null;
  const { done, total } = steps ? progress(steps) : { done: 0, total: 0 };
  return (
    <div className="flex flex-col gap-5">
      {warning ? (
        <a
          href={`#${warning.target}`}
          onClick={(e) => {
            e.preventDefault();
            onGo(warning.target);
          }}
          className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-900 hover:bg-amber-100/70 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="text-pretty">{warning.text}</span>
        </a>
      ) : null}

      {steps ? (
        <div className="flex flex-col gap-3">
          <div className="px-1">
            <h2 className="text-sm font-semibold text-slate-900 focus:outline-none" {...headingProps}>
              {CHECKLIST_TITLE}
            </h2>
            <p className="mt-0.5 text-xs text-slate-500 tabular-nums">{progressText(steps)}</p>
            <ProgressBar done={done} total={total} className="mt-2" />
          </div>
          {unknownSource ? (
            <p className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
              <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              {UNKNOWN_SOURCE_TEXT}
            </p>
          ) : null}
          <ol className="-mx-1 overflow-hidden rounded-xl border border-slate-200 bg-white" aria-label="Setup steps">
            {steps.map((s, i) => (
              <Step key={s.key} n={i + 1} step={s} current={current?.key === s.key} onGo={onGo} />
            ))}
          </ol>
          {activation.error ? (
            <p role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-900">
              {activation.error}
            </p>
          ) : null}
          <div className="flex flex-col gap-1.5">
            <Button
              onClick={activation.activate}
              disabled={!activation.ready || activation.busy}
              aria-busy={activation.busy || undefined}
              aria-describedby={hintId}
              className="w-full"
            >
              {activation.busy ? "Activating…" : ACTIVATE_LABEL}
            </Button>
            <p id={hintId} className="px-1 text-xs text-pretty text-slate-500">
              {activation.ready ? READY_TEXT : readyHint(steps)} Members see “Setup incomplete” until then.
            </p>
          </div>
        </div>
      ) : null}

      {sections.length ? (
        <div className="flex flex-col gap-2">
          <h2 className="px-1 text-xs font-semibold text-slate-500 focus:outline-none" {...(steps ? {} : headingProps)}>
            {ON_THIS_PAGE}
          </h2>
          <SectionList sections={sections} active={active} statuses={steps ? sectionStatuses(steps) : {}} onGo={onGo} />
        </div>
      ) : null}
    </div>
  );
}

/**
 * The setup page's navigation. lg and wider: a sticky left rail (`aside`); narrower: a sticky
 * bar under the header whose "Steps" button opens the same content in a left sheet (focus
 * trapped, Esc closes, focus back on the button; picking an entry closes it, then scrolls).
 *
 * `steps` (from `checklistSteps`, or null after setup / for someone who can't activate):
 * progress, the steps (the first open one is current) and "Make project active" (the same
 * status PATCH as the Project status section, enabled once every required step is done).
 * `sections` ({id, label}, the sections the page shows): "On this page" with scroll-spy.
 * `warning` ({text, target} or null): one row on top when something needs action.
 * `unknownSource`: the project's source isn't one this app can set up (said in words).
 * `settled` changes when sections mount late, so the spy observes them.
 */
export default function SetupRail({ api, steps, sections = [], warning = null, unknownSource = false, settled, onActivated, onToast }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState(false);
  const pending = useRef(null);
  const returnFocus = useReturnFocus();
  const active = useScrollSpy(sections.map((s) => s.id), settled);
  const ready = !!steps && readyToActivate(steps);
  const wide = useWide();

  // Below lg, a link to the rail (opened with `#setup-checklist`, or an in-page link to it)
  // opens the sheet: the rail itself is hidden there. Read on mount, before the page drops the
  // hash, and on every hash change.
  useEffect(() => {
    if (wide) return undefined;
    const openIfTargeted = () => {
      if (readHash() === RAIL_TARGET) setOpen(true);
    };
    openIfTargeted();
    window.addEventListener("hashchange", openIfTargeted);
    return () => window.removeEventListener("hashchange", openIfTargeted);
  }, [wide]);

  const activate = useCallback(async () => {
    if (!ready || busy) return;
    setBusy(true);
    setError("");
    try {
      await patchProjectStatus(api, "active");
      onToast?.("The project is active. Everyone on it can now use it.", "success");
      await onActivated?.();
    } catch (err) {
      setError(describeSetupError(err, "Couldn't make the project active — please try again."));
    } finally {
      setBusy(false);
    }
  }, [api, busy, onActivated, onToast, ready]);
  const activation = { ready, busy, error, activate };

  const goFromSheet = (target) => {
    pending.current = target;
    setOpen(false);
  };
  const body = { steps, activation, sections, active, warning, unknownSource };
  const counts = steps ? progress(steps) : null;
  const label = steps ? "Steps" : ON_THIS_PAGE;

  return (
    <>
      <div className="sticky top-0 z-20 -mx-4 mb-2 flex h-12 items-center gap-3 border-b border-slate-200 bg-white/90 px-4 backdrop-blur lg:hidden">
        {counts ? (
          <div className="flex min-w-0 flex-1 items-center gap-3">
            <span className="shrink-0 text-sm font-medium text-slate-800 tabular-nums">Setup: {progressText(steps)}</span>
            <ProgressBar done={counts.done} total={counts.total} className="w-full max-w-32" />
          </div>
        ) : (
          <span className="min-w-0 flex-1 truncate text-sm font-medium text-slate-800">Project setup</span>
        )}
        <Button
          id={wide ? undefined : RAIL_TARGET}
          variant="outline"
          size="sm"
          onClick={() => setOpen(true)}
          aria-haspopup="dialog"
          aria-expanded={open}
        >
          <ListChecks aria-hidden="true" />
          {label}
        </Button>
      </div>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent
          side="left"
          className="sm:w-[min(22rem,90vw)]"
          aria-describedby={undefined}
          closeLabel={`Close ${label.toLowerCase()}`}
          onOpenAutoFocus={returnFocus.onOpenAutoFocus}
          onCloseAutoFocus={(e) => {
            // a picked entry: its section takes focus; else back to the button that opened it
            const target = pending.current;
            pending.current = null;
            if (target && document.getElementById(target)) {
              e.preventDefault();
              goToSection(target);
              return;
            }
            returnFocus.onCloseAutoFocus(e);
          }}
        >
          <SheetHeader>
            <SheetTitle className="text-base">{steps ? CHECKLIST_TITLE : ON_THIS_PAGE}</SheetTitle>
          </SheetHeader>
          <div className="flex-1 overflow-y-auto px-5 py-4">
            <RailBody {...body} onGo={goFromSheet} />
          </div>
        </SheetContent>
      </Sheet>

      <aside className="hidden w-64 shrink-0 self-stretch lg:block">
        <nav
          aria-label="Project setup"
          className="sticky top-4 max-h-[calc(100vh-2rem)] overflow-y-auto rounded-2xl border border-slate-200 bg-white/80 p-4 shadow-sm"
        >
          <RailBody {...body} onGo={(target) => goToSection(target)} headingProps={wide ? { id: RAIL_TARGET, tabIndex: -1 } : undefined} />
        </nav>
      </aside>
    </>
  );
}
