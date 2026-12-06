import React, { useEffect } from "react";
import { Loader2, Pencil } from "lucide-react";
import { Badge } from "@/components/Badges";
import { CONFLICT_MARK, CUT_MARK_EDIT, NOT_SAVED, cellText, changeTime, cutMark, earlierTip } from "@/lib/internalEditing";
import { useItemKind } from "@/hooks/useItemKind";
import { formatDate } from "@/lib/dates";

const CLAMP = { 2: "line-clamp-2", 3: "line-clamp-3" };

/**
 * Header of an NYA column: its name plus an "NYA" badge (sort / filter stay AG Grid's); an
 * editable one also carries a pencil, said as "editable" to screen readers.
 */
export function NyaHeader({ displayName, editable = false }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      {editable ? <Pencil className="h-3 w-3 shrink-0 text-sky-700" aria-hidden="true" /> : null}
      <span className="truncate">{displayName}</span>
      <Badge className="border-sky-200 bg-sky-50 text-sky-800">NYA</Badge>
      {editable ? <span className="sr-only">editable</span> : null}
    </span>
  );
}

/** The header of an NYA column the user can edit (pencil). */
export const NyaEditableHeader = (props) => <NyaHeader {...props} editable />;

/**
 * An NYA cell: the shown value (labels, never ids), clamped for text / notes with the full text on
 * hover, and its save state in words: saving, "Not saved" + Retry, "Your change wasn't saved".
 * Marks the grid cell aria-readonly when it can't be edited.
 */
export default function InternalCell(props) {
  const ui = useItemKind();
  const { value, data, colDef, context, eGridCell, clamp } = props;
  const column = colDef?.context?.internal;
  const key = colDef?.field;
  const cut = Array.isArray(data?._internalTrunc) && data._internalTrunc.includes(key);
  // a cut note is editable too: its whole text is read first
  const editable =
    (typeof colDef?.editable === "function" ? !!colDef.editable(props) : !!colDef?.editable) ||
    (cut && !!context?.canEditInternal && !context?.readOnlyInternal);

  useEffect(() => {
    eGridCell?.setAttribute?.("aria-readonly", editable ? "false" : "true");
  }, [eGridCell, editable]);

  const status = data?._editState?.[key];
  const earlier = Array.isArray(data?._earlierRound) && data._earlierRound.includes(key);
  const text = cellText(column, value);
  const shown = cut ? `${text}…` : text;
  const last = context?.lastChange?.[`${data?.id}|${key}`];
  const changed = last?.updatedBy ? `Changed by ${last.updatedBy}${last.updatedAt ? `, ${changeTime(last.updatedAt)}` : ""}` : "";
  const title = [clamp && text !== "—" ? text : "", cut ? (editable ? CUT_MARK_EDIT : cutMark(ui.kind)) : "", changed].filter(Boolean).join("\n") || undefined;

  return (
    <div className="group/nya relative">
      <div className={`${clamp ? CLAMP[clamp] : ""} ${text === "—" ? "text-slate-400" : ""}`} title={title}>
        {shown}
      </div>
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
      {status === "failed" ? (
        <div className="flex items-center gap-2 text-xs font-medium text-amber-800">
          {NOT_SAVED}
          <button
            type="button"
            className="rounded-sm font-semibold text-sky-700 underline underline-offset-2 hover:text-sky-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-sky-600"
            onClick={(e) => {
              e.stopPropagation();
              context?.onRetryInternal?.(data.id, column);
            }}
          >
            Retry
          </button>
        </div>
      ) : null}
      {status === "conflict" ? <div className="text-xs font-medium text-amber-800">{CONFLICT_MARK}</div> : null}
      {editable && !status ? (
        <Pencil
          className="pointer-events-none absolute right-0 top-0.5 h-3 w-3 text-slate-500 opacity-0 group-hover/nya:opacity-100 [.ag-cell-focus_&]:opacity-100"
          aria-hidden="true"
        />
      ) : null}
    </div>
  );
}
