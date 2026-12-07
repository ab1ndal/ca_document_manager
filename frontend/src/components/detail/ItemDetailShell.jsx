import React, { useCallback, useEffect, useRef, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Check, ChevronLeft, ChevronRight, Undo2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge, NewStateBadge } from "@/components/Badges";
import Toaster from "@/components/Toaster";
import { useReturnFocus } from "@/hooks/useReturnFocus";
import { useDetailCache, useNeighbourPrefetch } from "@/hooks/useDetailPrefetch";
import { NotFoundError, isAbortError } from "@/lib/api";
import { DEFAULT_KIND, kindUi, numberLabel } from "@/lib/itemKinds";
import { neighbors, reviewState } from "@/lib/rfiDetail";

export const DETAIL_TIMEOUT_MS = 8000;

/**
 * The stored item at `path(itemId)` (database only). `openSeq` changes on every open/step, so a
 * reopened item starts from loading and fresh data, never an earlier result or error; within
 * one open, a failed Retry keeps the item already shown. A copy in `cache` (prefetched while
 * stepping) is shown at once while the fresh read runs, then replaced by it ("show, then
 * refresh"); every fresh result is put back in `cache`.
 */
function useItemDetail(api, itemId, openSeq, cache, path) {
  const [attempt, setAttempt] = useState(0);
  // `key` = the request a result belongs to; loading is "no result for the current request yet".
  const [res, setRes] = useState({ key: null, session: null, detail: null, error: null });
  const session = itemId ? `${openSeq}:${itemId}` : null;
  const key = session ? `${session}#${attempt}` : null;

  useEffect(() => {
    if (!itemId) return undefined;
    const ctrl = new AbortController();
    const reqSession = `${openSeq}:${itemId}`;
    const reqKey = `${reqSession}#${attempt}`;
    api
      .get(path(itemId), { timeoutMs: DETAIL_TIMEOUT_MS, signal: ctrl.signal })
      .then((detail) => {
        cache.set(itemId, detail);
        setRes({ key: reqKey, session: reqSession, detail, error: null });
      })
      .catch((error) => {
        if (isAbortError(error)) return;
        setRes((s) => ({ key: reqKey, session: reqSession, detail: s.session === reqSession ? s.detail : null, error }));
      });
    return () => ctrl.abort();
  }, [api, itemId, openSeq, attempt, cache, path]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  const loading = !!key && res.key !== key;
  const fresh = session && res.session === session ? res.detail : null;
  const error = res.key === key ? res.error : null;
  return {
    // a held (prefetched) copy only while the fresh read is pending: after an error the panel
    // shows the error alone, never an older copy that looks current
    detail: fresh ?? (session && !error ? cache.get(itemId) : null),
    error,
    loading,
    // the current request's own detail is in: neighbours may be read ahead
    ready: !!fresh && !loading && !error,
    retry,
  };
}

/** Bottom bar for views with a review pile: where the item is placed and why, and the decision on offer. */
function ReviewBar({ ui, placement, onDecide, canDecide, allowDecide, pending }) {
  const state = reviewState(placement);
  if (!state) return null;
  const row = placement.row;
  const busy = !!pending?.[row.id];
  const ident = numberLabel(row, ui) || `this ${ui.countOne}`;
  // RFI views are increments; other kinds' saved views are just views
  const scope = ui.kind === DEFAULT_KIND ? "increment" : "view";
  const off = !canDecide || busy;
  const showButtons = allowDecide && state.actions.length > 0;

  return (
    <footer className="shrink-0 border-t border-slate-200 bg-slate-50 px-6 py-3">
      <div className="flex flex-wrap items-start gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1 space-y-0.5" aria-live="polite">
          <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-900">
            {state.placement}
            {state.stale ? (
              <Badge className="border-amber-200 bg-amber-50 text-amber-800" title={`The evidence changed since this ${ui.countOne} was decided`}>
                Signals changed
              </Badge>
            ) : null}
          </p>
          {state.reason ? <p className="text-xs text-slate-600"><span className="text-slate-500">Why: </span>{state.reason}</p> : null}
          {state.matchedBy ? <p className="text-xs text-slate-600"><span className="text-slate-500">Matched by: </span>{state.matchedBy}</p> : null}
        </div>
        {showButtons ? (
          <div className="flex shrink-0 gap-2">
            {state.actions.includes("accepted") ? (
              <Button type="button" size="sm" variant="outline" className="border-emerald-200 text-emerald-700 hover:bg-emerald-50 hover:text-emerald-800" disabled={off} onClick={() => onDecide(row, "accepted")} aria-label={`Accept ${ui.noun} ${ident} into this ${scope}`}>
                <Check className="h-3.5 w-3.5" aria-hidden="true" /> Accept
              </Button>
            ) : null}
            {state.actions.includes("rejected") ? (
              <Button type="button" size="sm" variant="outline" className="border-rose-200 text-rose-700 hover:bg-rose-50 hover:text-rose-800" disabled={off} onClick={() => onDecide(row, "rejected")} aria-label={`Reject ${ui.noun} ${ident} from this ${scope}`}>
                <X className="h-3.5 w-3.5" aria-hidden="true" /> Reject
              </Button>
            ) : null}
            {state.actions.includes("undo") ? (
              <Button type="button" size="sm" variant="outline" disabled={off} onClick={() => onDecide(row, null)} aria-label={`Undo the decision for ${ui.noun} ${ident}`}>
                <Undo2 className="h-3.5 w-3.5" aria-hidden="true" /> Undo
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>
      {showButtons && !canDecide ? (
        <p className="mt-1.5 text-xs text-slate-500">Accept/Reject are paused while showing saved data.</p>
      ) : null}
      {!allowDecide && state.actions.length ? (
        <p className="mt-1.5 text-xs text-slate-500">View only — your PM or team decides which {ui.countMany} belong here.</p>
      ) : null}
    </footer>
  );
}

/** Bottom bar for an item opened by its number that the current view does not list. */
function NotInViewBar({ view }) {
  return (
    <footer className="shrink-0 border-t border-slate-200 bg-slate-50 px-6 py-3" aria-live="polite">
      <p className="text-sm font-semibold text-slate-900">Not in this view</p>
      <p className="text-xs text-slate-600">
        Opened by its number{view ? ` — ${view} doesn't list it` : ""}, so there is nothing to accept or reject here.
      </p>
    </footer>
  );
}

/**
 * Right-side sheet with one whole item of `kind`, shared by every kind; what it shows comes
 * from `spec` (one per kind):
 * - `path(id)`: the stored detail route (database only);
 * - `item(detail, row)`: the item shown (the stored one, else the table row);
 * - `header({item, detail, row})` -> `{label, badges, title, note}` (badges: nodes);
 * - `loadErrorText(error)`: a failed read in words;
 * - `Body`: the sections under the header (`{item, detail, row, error, loading, itemId, api,
 *   lookups, canDownload, nyaFields}` plus the kind's own `bodyProps`).
 * Shows the row it was opened from at once, then the stored detail. `list` = the rows it was
 * opened from, in display order, for Previous / Next. Esc / Close return focus to what opened
 * it. `placement` ({bucket, row} in the loaded view, or null) adds the review bar: why the item
 * is placed there, and Accept / Reject / Undo through the same `onDecide` as the Needs review
 * list (`allowDecide` = permission, `canDecide` = live data, `pending` = in flight). `openSeq`
 * changes per open/step (fresh fetch). `toasts`/`onDismissToast`: the page's messages shown
 * inside the sheet while it is open (a modal hides everything outside it from screen readers,
 * and a click outside would close it). `focusFallbacks` -> where focus goes on close when the
 * opener is gone. `notInView` (opened by its number, not listed in the current view): a note
 * naming the view (a string) instead of the review bar.
 */
export default function ItemDetailShell({
  kind = DEFAULT_KIND, spec, open, itemId, openSeq = 0, row, list, onNavigate, onClose, api, lookups, canDownload,
  placement, onDecide, canDecide = false, allowDecide = false, pending = {},
  toasts = [], onDismissToast, focusFallbacks, notInView = null, nyaFields = null, bodyProps = null,
}) {
  const ui = kindUi(kind);
  const detailCache = useDetailCache(api, open);
  const { detail, error, loading, ready, retry } = useItemDetail(api, open ? itemId : null, openSeq, detailCache, spec.path);
  const returnFocus = useReturnFocus(focusFallbacks);
  const contentRef = useRef(null);
  const bodyRef = useRef(null);

  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
  }, [itemId]);

  const item = spec.item(detail, row);
  const nav = neighbors(list, itemId);
  useNeighbourPrefetch(detailCache, {
    api, open, ready, prevId: nav.prev?.id ?? null, nextId: nav.next?.id ?? null,
    path: spec.path, timeoutMs: DETAIL_TIMEOUT_MS,
  });
  const head = spec.header({ item, detail, row });
  const Body = spec.Body;

  return (
    <DialogPrimitive.Root open={open} onOpenChange={(next) => (next ? null : onClose())}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-slate-900/30 data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=closed]:animate-out data-[state=closed]:fade-out-0 motion-reduce:animate-none" />
        <DialogPrimitive.Content
          ref={contentRef}
          tabIndex={-1}
          aria-describedby={undefined}
          onOpenAutoFocus={(e) => {
            returnFocus.onOpenAutoFocus();
            // focus the sheet itself: Esc works at once, Tab reaches the controls in order
            e.preventDefault();
            contentRef.current?.focus();
          }}
          onCloseAutoFocus={returnFocus.onCloseAutoFocus}
          className="fixed inset-y-0 right-0 z-50 flex w-full flex-col border-l border-slate-200 bg-white shadow-[-8px_0_32px_-12px_rgba(15,23,42,0.25)] duration-200 ease-out focus:outline-none data-[state=open]:animate-in data-[state=open]:slide-in-from-right data-[state=closed]:animate-out data-[state=closed]:slide-out-to-right motion-reduce:animate-none sm:w-[min(46rem,92vw)]"
        >
          <header className="shrink-0 border-b border-slate-200 px-6 pb-4 pt-4">
            <div className="flex items-center gap-2">
              <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                <span className="text-sm font-semibold text-slate-600 tabular-nums">{head.label}</span>
                {head.badges}
                <NewStateBadge state={row?.newState} />
              </div>
              {nav.total > 1 && nav.index >= 0 ? (
                <div className="flex items-center gap-1">
                  <Button type="button" variant="ghost" size="icon" disabled={!nav.prev} onClick={() => onNavigate(nav.prev)} aria-label={`Previous ${ui.countOne}`} title={`Previous ${ui.countOne}`}>
                    <ChevronLeft className="h-4 w-4" aria-hidden="true" />
                  </Button>
                  <span className="min-w-[4.5rem] text-center text-xs text-slate-500 tabular-nums" aria-live="polite">
                    {nav.index + 1} of {nav.total}
                  </span>
                  <Button type="button" variant="ghost" size="icon" disabled={!nav.next} onClick={() => onNavigate(nav.next)} aria-label={`Next ${ui.countOne}`} title={`Next ${ui.countOne}`}>
                    <ChevronRight className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
              ) : null}
              <DialogPrimitive.Close asChild>
                <Button type="button" variant="ghost" size="icon" aria-label={`Close ${ui.countOne} details`} title="Close (Esc)">
                  <X className="h-4 w-4" aria-hidden="true" />
                </Button>
              </DialogPrimitive.Close>
            </div>
            <DialogPrimitive.Title className="mt-2 text-lg font-semibold leading-snug tracking-tight text-balance text-slate-900">
              {head.title}
            </DialogPrimitive.Title>
            {head.note ? <p className="mt-1 text-xs text-slate-600">{head.note}</p> : null}
          </header>

          {loading && !detail ? (
            <div className="h-0.5 shrink-0 animate-pulse bg-sky-500 motion-reduce:animate-none" role="progressbar" aria-label={`Loading the full ${ui.countOne}`} />
          ) : null}

          <div ref={bodyRef} className="min-h-0 flex-1 space-y-7 overflow-y-auto px-6 py-5">
            {error ? (
              <div role="alert" className="flex items-center gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-sm text-rose-900">
                <p className="flex-1">
                  {spec.loadErrorText(error)}
                  {!detail && row && !(error instanceof NotFoundError) ? " Showing the table's copy." : ""}
                </p>
                {error instanceof NotFoundError ? null : (
                  <Button type="button" size="sm" variant="outline" onClick={retry}>Retry</Button>
                )}
              </div>
            ) : null}

            <Body
              item={item}
              detail={detail}
              row={row}
              error={error}
              loading={loading}
              itemId={itemId}
              api={api}
              lookups={lookups}
              canDownload={canDownload}
              nyaFields={nyaFields}
              {...(bodyProps || {})}
            />
          </div>

          <Toaster toasts={toasts} onDismiss={onDismissToast} inline />
          <ReviewBar ui={ui} placement={placement} onDecide={onDecide} canDecide={canDecide} allowDecide={allowDecide} pending={pending} />
          {!placement && notInView !== null ? <NotInViewBar view={notInView} /> : null}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
