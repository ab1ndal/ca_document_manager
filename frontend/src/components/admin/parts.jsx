import React from "react";
import {
  Check, CircleAlert, CircleHelp, Clock, Loader, Moon, PauseCircle, PlugZap, RotateCw, Settings2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";

const ICONS = { Check, CircleAlert, CircleHelp, Clock, Loader, Moon, PauseCircle, PlugZap, Settings2 };

const TONES = {
  red: "border-red-200 bg-red-50 text-red-800",
  amber: "border-amber-200 bg-amber-50 text-amber-900",
  slate: "border-slate-200 bg-slate-50 text-slate-700",
  sky: "border-sky-200 bg-sky-50 text-sky-800",
  emerald: "border-emerald-100 bg-emerald-50/60 text-emerald-800",
};

/** A health chip: visible label + aria-hidden icon (never colour alone). */
export function HealthBadge({ health, title }) {
  const Icon = ICONS[health.icon] ?? CircleHelp;
  return (
    <span
      title={title || undefined}
      data-health={health.state}
      className={cn(
        "inline-flex max-w-full items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium",
        TONES[health.tone] ?? TONES.slate
      )}
    >
      <Icon
        aria-hidden="true"
        className={cn("h-3.5 w-3.5 shrink-0", health.state === "running" && "motion-safe:animate-spin")}
      />
      <span className="min-w-0 text-pretty">{health.label}</span>
    </span>
  );
}

/** A loud, inline failure with Retry. */
export function ErrorLine({ message, onRetry, className }) {
  return (
    <div role="alert" className={cn("flex flex-wrap items-center gap-3 rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-900", className)}>
      <CircleAlert className="h-4 w-4 shrink-0" aria-hidden="true" />
      <span className="min-w-0 flex-1">{message}</span>
      {onRetry ? (
        <Button size="sm" variant="outline" onClick={onRetry} className="border-red-300 bg-white">
          <RotateCw aria-hidden="true" />
          Retry
        </Button>
      ) : null}
    </div>
  );
}

export function Loading({ label }) {
  return (
    <p role="status" className="flex items-center gap-2 px-1 py-6 text-sm text-slate-600">
      <Loader className="h-4 w-4 motion-safe:animate-spin" aria-hidden="true" />
      {label}
    </p>
  );
}

/** A titled block on a tab (no nested cards). */
export function Section({ title, note, actions, children, className }) {
  return (
    <section className={cn("border border-nya-rule bg-white shadow-[0_1px_2px_rgb(20_40_20/0.05)]", className)}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 border-b border-nya-rule px-4 py-3">
        <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
        {note ? <p className="text-xs text-slate-500">{note}</p> : null}
        {actions}
      </div>
      <div>{children}</div>
    </section>
  );
}

/** One labelled number in a `<dl>` grid. */
export function Stat({ label, value }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs text-slate-600">{label}</dt>
      <dd className="text-sm font-medium tabular-nums text-slate-900">{value ?? "–"}</dd>
    </div>
  );
}

/** A part of an answer the server couldn't read (the rest still shows). */
export function Unreadable() {
  return <p className="px-4 py-4 text-sm text-red-900">Couldn't read this part.</p>;
}

/** A small wide-table frame: scrolls sideways, first column sticky. */
export function StatTable({ caption, columns, rows, empty = "Nothing yet." }) {
  if (!rows?.length) return <p className="px-4 py-4 text-sm text-slate-600">{empty}</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-max text-left text-sm tabular-nums">
        <caption className="sr-only">{caption}</caption>
        <thead className="bg-slate-50 text-xs text-slate-600">
          <tr>
            {columns.map((c, i) => (
              <th key={c.key} scope="col" className={cn("whitespace-nowrap px-4 py-2 font-medium", i === 0 && "sticky left-0 bg-slate-50", c.num && "text-right")}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, ri) => (
            <tr key={ri} className="border-t border-slate-100">
              {columns.map((c, i) => {
                const v = c.render ? c.render(r) : r[c.key];
                return i === 0 ? (
                  <th key={c.key} scope="row" className="sticky left-0 whitespace-nowrap bg-white px-4 py-2 font-medium text-slate-800">{v}</th>
                ) : (
                  <td key={c.key} className={cn("whitespace-nowrap px-4 py-2 text-slate-700", c.num && "text-right")}>{v ?? "–"}</td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A confirmation for an action (`confirm` = {title, body, action, run}). */
export function ConfirmDialog({ confirm, onClose }) {
  return (
    <Dialog open={!!confirm} onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent role="alertdialog" className="max-w-md rounded-2xl border-slate-200 p-0">
        <DialogHeader className="px-6 pb-2 pt-5">
          <DialogTitle className="text-base">{confirm?.title}</DialogTitle>
          <DialogDescription className="text-pretty text-slate-600">{confirm?.body}</DialogDescription>
        </DialogHeader>
        <DialogFooter className="gap-2 px-6 pb-5 pt-3">
          <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
          <Button
            type="button"
            onClick={() => {
              const run = confirm?.run;
              onClose();
              run?.();
            }}
          >
            {confirm?.action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
