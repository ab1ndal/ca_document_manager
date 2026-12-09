import React, { useContext, useEffect, useId, useRef, useState } from "react";
import { SectionTabsContext } from "./sectionTabs";
import { AlertTriangle, Check, CheckCircle2, Copy, Info, X, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { cn } from "@/lib/utils";
import { useReturnFocus } from "@/hooks/useReturnFocus";

/**
 * One setup section: a titled panel with optional actions on the right of its heading. `id`
 * makes it a link target (`?page=setup#fields`, the setup checklist); it can take focus when a
 * link moves there, so keyboard users continue from it.
 */
export function Section({ id, title, description, actions, children, className }) {
  const headingId = useId();
  // a per-kind section's RFIs / Submittals switch (ProjectSetupPage), under the heading;
  // sections nested inside never repeat it
  const tabs = useContext(SectionTabsContext);
  return (
    <section
      id={id}
      tabIndex={id ? -1 : undefined}
      aria-labelledby={headingId}
      className={cn("scroll-mt-16 lg:scroll-mt-4 rounded-2xl border border-slate-200 bg-white px-6 py-5 shadow-sm focus:outline-none", className)}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
        <div className="min-w-0 flex-1">
          <h3 id={headingId} className="text-base font-semibold tracking-tight text-slate-900">{title}</h3>
          {description ? <p className="mt-1 text-sm text-pretty text-slate-500">{description}</p> : null}
        </div>
        {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {tabs ? <div className="mt-3">{tabs}</div> : null}
      {children ? (
        <SectionTabsContext.Provider value={null}>
          <div className="mt-4">{children}</div>
        </SectionTabsContext.Provider>
      ) : null}
    </section>
  );
}

/**
 * One block inside a section (e.g. the ACC section's "Connection" and "Project"): a smaller
 * heading, optional description and actions, no panel of its own. Blocks after the first are
 * set off by a hairline. `id` makes it a link target (the setup checklist), like `Section`.
 */
export function Block({ id, title, description, actions, children, className }) {
  const headingId = useId();
  return (
    <div
      id={id}
      tabIndex={id ? -1 : undefined}
      role="group"
      aria-labelledby={headingId}
      className={cn(
        "scroll-mt-16 lg:scroll-mt-4 focus:outline-none [&+&]:mt-6 [&+&]:border-t [&+&]:border-slate-100 [&+&]:pt-5",
        className
      )}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between sm:gap-6">
        <div className="min-w-0 flex-1">
          <h4 id={headingId} className="text-sm font-semibold text-slate-900">{title}</h4>
          {description ? <p className="mt-0.5 text-sm text-pretty text-slate-500">{description}</p> : null}
        </div>
        {actions ? <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {children ? <div className="mt-3">{children}</div> : null}
    </div>
  );
}

/** Label / value rows. `rows`: [{label, value}]; empty values read "—" by default. */
export function Facts({ rows }) {
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-2.5 text-sm sm:grid-cols-[10rem_minmax(0,1fr)]">
      {rows.map(({ label, value }) => (
        <React.Fragment key={label}>
          <dt className="text-slate-500">{label}</dt>
          <dd className="min-w-0 break-words text-slate-800">{value ?? <span className="text-slate-500">—</span>}</dd>
        </React.Fragment>
      ))}
    </dl>
  );
}

const COPIED_MS = 2000;

/**
 * A value the user hands to someone else (e.g. the app id for ACC): read-only, selectable, with
 * Copy. Without a clipboard (non-secure origin, blocked) the text is selected so Ctrl+C works.
 * `name` is what the toasts call it ("Client id"), `label` names the field for screen readers.
 */
export function CopyValue({ value, name, label, onToast }) {
  const field = useRef(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return undefined;
    const t = setTimeout(() => setCopied(false), COPIED_MS);
    return () => clearTimeout(t);
  }, [copied]);

  const selectAll = () => {
    field.current?.focus();
    field.current?.select();
  };
  const copy = async () => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error("no clipboard");
      await navigator.clipboard.writeText(value);
      setCopied(true);
      onToast?.(`${name} copied.`, "success");
    } catch {
      selectAll();
      onToast?.(`Couldn't copy — the ${name.toLowerCase()} is selected, press Ctrl+C.`, "error");
    }
  };

  return (
    <div className="flex max-w-md items-center gap-2">
      <input
        ref={field}
        readOnly
        value={value}
        aria-label={label}
        onFocus={(e) => e.target.select()}
        className="h-8 min-w-0 flex-1 rounded-md border border-slate-200 bg-slate-50 px-2.5 font-mono text-xs text-slate-800 selection:bg-sky-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500"
      />
      <Button type="button" variant="outline" size="sm" onClick={copy} aria-live="polite">
        {copied ? <Check aria-hidden="true" className="text-emerald-600" /> : <Copy aria-hidden="true" />}
        {copied ? "Copied" : "Copy"}
      </Button>
    </div>
  );
}

const NOTE_TONES = {
  info: { box: "border-slate-200 bg-slate-50 text-slate-700", icon: Info },
  success: { box: "border-emerald-200 bg-emerald-50 text-emerald-900", icon: CheckCircle2 },
  warning: { box: "border-amber-200 bg-amber-50 text-amber-900", icon: AlertTriangle },
  error: { box: "border-rose-200 bg-rose-50 text-rose-900", icon: XCircle },
};

/** Inline message. Errors interrupt screen readers; everything else is announced politely. */
export function Note({ tone = "info", children, onDismiss, className }) {
  const { box, icon: Icon } = NOTE_TONES[tone] || NOTE_TONES.info;
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn("flex items-start gap-2.5 rounded-xl border px-3.5 py-2.5 text-sm", box, className)}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1 text-pretty">{children}</div>
      {onDismiss ? (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss message"
          className="rounded-sm opacity-70 hover:opacity-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}

/** Small round status dot + text. */
export function StatusDot({ tone = "slate", children }) {
  const dot = { emerald: "bg-emerald-500", rose: "bg-rose-500", amber: "bg-amber-500", slate: "bg-slate-300" }[tone];
  return (
    <span className="inline-flex items-center gap-2 font-medium text-slate-800">
      <span className={cn("h-2 w-2 shrink-0 rounded-full", dot)} aria-hidden="true" />
      {children}
    </span>
  );
}

/**
 * Confirmation for a destructive or consequential action. Radix traps focus, closes on Escape
 * and returns focus to the opener. `busy` keeps it open while the action runs.
 * `focusFallbacks` () => elements to focus instead when the opener is gone (e.g. its row was
 * deleted), so focus never drops to the page body.
 */
export function ConfirmDialog({ open, onOpenChange, title, children, confirmLabel, destructive = false, busy = false, onConfirm, focusFallbacks }) {
  const returnFocus = useReturnFocus(focusFallbacks);
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="max-w-md gap-5 rounded-2xl border-slate-200 bg-white" {...returnFocus}>
        <DialogHeader className="text-left">
          <DialogTitle className="text-base">{title}</DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-sm text-pretty text-slate-600">{children}</div>
          </DialogDescription>
        </DialogHeader>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Cancel
          </Button>
          <Button
            // the theme has no destructive-foreground colour, so the danger style is explicit
            className={destructive ? "bg-rose-600 text-white shadow-sm hover:bg-rose-700" : undefined}
            onClick={onConfirm}
            disabled={busy}
            aria-busy={busy || undefined}
          >
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
