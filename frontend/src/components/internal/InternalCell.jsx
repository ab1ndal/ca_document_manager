import React, { useEffect } from "react";
import { Loader2, Pencil, X } from "lucide-react";
import { Badge } from "@/components/Badges";
import { CONFLICT_MARK, CUT_MARK_EDIT, NOT_SAVED, cellText, changeTime, cutMark, earlierTip, heldLine } from "@/lib/internalEditing";
import { lockOnCell } from "@/lib/cellLocks";
import LockChip from "@/components/internal/LockChip.jsx";
import { TeamCell } from "@/components/internal/PersonPicker.jsx";
import { FilesCell } from "@/components/internal/FilesPicker.jsx";
import { DISMISS_FAILED, suggestionsOf, withSuggestions } from "@/lib/autofill";
import { useItemKind } from "@/hooks/useItemKind";
import { formatDate } from "@/lib/dates";

const CLAMP = { 2: "line-clamp-2", 3: "line-clamp-3" };
const LINK =
  "rounded-sm font-semibold text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600";

/**
 * Header of an NYA column: its name plus an "NYA" badge (sort / filter stay AG Grid's); an
 * editable one also carries a pencil, said as "editable" to screen readers.
 */
export function NyaHeader({ displayName, editable = false }) {
  return (
    <span className="flex min-w-0 max-w-full items-center gap-1.5">
      {editable ? <Pencil className="h-3 w-3 shrink-0 text-sky-700" aria-hidden="true" /> : null}
      <span className="grid-header-text min-w-0">{displayName}</span>
      <Badge className="shrink-0 border-sky-200 bg-sky-50 text-sky-800">NYA</Badge>
      {editable ? <span className="sr-only">editable</span> : null}
    </span>
  );
}

/** The header of an NYA column the user can edit (pencil). */
export const NyaEditableHeader = (props) => <NyaHeader {...props} editable />;

/**
 * An NYA cell: the shown value (labels, never ids), clamped for text / notes with the full text on
 * hover, and its save state in words: saving, "Not saved" + Retry, "Your change wasn't saved".
 * A cell someone else is editing shows who (LockChip; take over / "Edit here" by mouse here,
 * by Enter on the cell). A held edit (typed text kept after a refusal or a take-over) says why,
 * with Retry and, when there is something to compare, Review (opens the item).
 * Marks the grid cell aria-readonly when it can't be edited.
 */
export default function InternalCell(props) {
  const ui = useItemKind();
  const { value, data, colDef, context, eGridCell, clamp } = props;
  const column = colDef?.context?.internal;
  const key = colDef?.field;
  const cut = Array.isArray(data?._internalTrunc) && data._internalTrunc.includes(key);
  const lock = data?.id != null && key ? lockOnCell(context, data.id, key) : null;
  // a cut note is editable too: its whole text is read first
  const editable =
    (typeof colDef?.editable === "function" ? !!colDef.editable(props) : !!colDef?.editable) ||
    (cut && !lock && !!context?.canEditInternal && !context?.readOnlyInternal);

  useEffect(() => {
    eGridCell?.setAttribute?.("aria-readonly", editable ? "false" : "true");
  }, [eGridCell, editable]);

  const status = data?._editState?.[key];
  const held = status === "held" ? heldLine(context?.edits?.[`${data?.id}|${key}`], !!lock) : null;
  const earlier = Array.isArray(data?._earlierRound) && data._earlierRound.includes(key);
  const text = cellText(column, value, context?.internalPeople);
  const shown = cut ? `${text}…` : text;
  const last = context?.lastChange?.[`${data?.id}|${key}`];
  const changed = last?.updatedBy ? `Changed by ${last.updatedBy}${last.updatedAt ? `, ${changeTime(last.updatedAt)}` : ""}` : "";
  const title = [clamp && text !== "—" ? text : "", cut ? (editable ? CUT_MARK_EDIT : cutMark(ui.kind)) : "", changed].filter(Boolean).join("\n") || undefined;

  // auto-fill finds a cell a person wrote lacks (`_suggest`): "+N", adding them is a normal save
  const suggested = editable ? suggestionsOf(data, key) : [];
  const addSuggested = (e) => {
    e.stopPropagation();
    props.node?.setDataValue?.(key, withSuggestions(column, value, suggested));
  };
  // Dismiss: stored per value, so they never come back on this cell
  const dismissSuggested = (e) => {
    e.stopPropagation();
    Promise.resolve(context.onDismissSuggestions(data, column, suggested)).catch(() =>
      context?.onToast?.(DISMISS_FAILED, "error")
    );
  };

  return (
    <div className="group/nya relative">
      {column?.type === "files" ? (
        <FilesCell value={value} data={data} context={context} />
      ) : column?.type === "person" ? (
        // initials chips (aria-hidden) with the whole team in sr-only text, never ids
        <div className="flex min-w-0 items-center" title={changed || undefined}>
          <TeamCell value={value} map={context?.internalPeople} />
        </div>
      ) : (
        <div className={`${clamp ? CLAMP[clamp] : ""} ${text === "—" ? "text-slate-400" : ""}`} title={title}>
          {shown}
        </div>
      )}
      {earlier ? (
        <div className="text-xs text-slate-600" title={earlierTip(data?._backWithNya ? formatDate(data._backWithNya) : "", ui.kind)}>
          Earlier round
        </div>
      ) : null}
      {status === "saving" ? (
        <div className="flex items-center gap-1 text-xs text-slate-600">
          <Loader2 className="h-3 w-3 animate-spin motion-reduce:animate-none" aria-hidden="true" />
          Saving…
        </div>
      ) : null}
      {status === "failed" || status === "held" ? (
        <div className="flex flex-wrap items-center gap-x-2 text-xs font-medium text-amber-800">
          {held ? held.text : NOT_SAVED}
          <button
            type="button"
            className={LINK}
            onClick={(e) => {
              e.stopPropagation();
              context?.onRetryInternal?.(data.id, column);
            }}
          >
            Retry
          </button>
          {held?.review && context?.onReviewInternal ? (
            <button
              type="button"
              className={LINK}
              onClick={(e) => {
                e.stopPropagation();
                context.onReviewInternal(data, column);
              }}
            >
              Review
            </button>
          ) : null}
        </div>
      ) : null}
      {suggested.length && !status ? (
        <button
          type="button"
          className={`${LINK} text-xs`}
          title={`Found in ACC, not in this cell: ${suggested.map((x) => (typeof x === "object" ? x.name : x)).join("; ")}. Click to add.`}
          aria-label={`Add ${suggested.length} found in ACC`}
          onClick={addSuggested}
        >
          +{suggested.length}
        </button>
      ) : null}
      {suggested.length && !status && context?.onDismissSuggestions ? (
        <button
          type="button"
          className={`${LINK} ml-1 inline-flex align-middle`}
          title="Dismiss: don't suggest these again for this cell"
          aria-label={`Dismiss ${suggested.length} found in ACC`}
          onClick={dismissSuggested}
        >
          <X className="h-3 w-3" aria-hidden="true" />
        </button>
      ) : null}
      {status === "conflict" ? <div className="text-xs font-medium text-amber-800">{CONFLICT_MARK}</div> : null}
      {lock && context?.canEditInternal ? (
        <LockChip
          lock={lock}
          canTakeOver={!!context?.canTakeOver}
          onAction={
            lock.otherTab
              ? () => context?.onEditHere?.(data, column)
              : context?.canTakeOver
                ? () => context?.onAskTakeOver?.(data, column, lock)
                : undefined
          }
        />
      ) : null}
      {editable && !status ? (
        <Pencil
          className="pointer-events-none absolute right-0 top-0.5 h-3 w-3 text-slate-500 opacity-0 group-hover/nya:opacity-100 [.ag-cell-focus_&]:opacity-100"
          aria-hidden="true"
        />
      ) : null}
    </div>
  );
}
