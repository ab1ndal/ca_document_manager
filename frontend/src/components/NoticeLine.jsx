import React, { useId, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, Info, X } from "lucide-react";
import { useItemKind } from "@/hooks/useItemKind";

// Hidden notices last the browser session (sessionStorage), never across sign-ins or days.
const HIDDEN_PREFIX = "cadm-ui:notices-hidden:";
function readHidden(key) {
  try {
    return window.sessionStorage.getItem(HIDDEN_PREFIX + key);
  } catch {
    return null;
  }
}
function writeHidden(key, texts) {
  try {
    window.sessionStorage.setItem(HIDDEN_PREFIX + key, texts);
  } catch {
    /* best-effort: hidden for this render only */
  }
}

/**
 * The view's notices on one quiet line: the first notice (attention first) and "Details" to
 * list them all. Informational, not an alarm: neutral colours; a sync warning only tints the icon.
 * `notices` = buildNotices(...) from lib/notices. A notice with `rfis` lists them by number under
 * it in Details; `onOpenRfi(rfi)` (optional) opens one in the detail panel.
 * `dismissKey` (e.g. the project id): adds ✕, which hides these notices for the browser session;
 * a notice that changes (another count, a new one) shows the line again.
 */
export default function NoticeLine({ notices = [], defaultOpen = false, onOpenRfi, dismissKey = null, onDismissed }) {
  const ui = useItemKind();
  const [open, setOpen] = useState(defaultOpen);
  const listId = useId();
  const shownTexts = notices.map((n) => n.text).join("\n");
  const [hiddenNow, setHiddenNow] = useState(null); // what ✕ hid on this render's notices
  if (!notices.length) return null;
  if (dismissKey != null && (hiddenNow === `${dismissKey}\n${shownTexts}` || readHidden(dismissKey) === shownTexts)) return null;
  const dismiss = () => {
    writeHidden(dismissKey, shownTexts);
    setHiddenNow(`${dismissKey}\n${shownTexts}`);
    onDismissed?.(); // the focused ✕ goes away with the line: the caller moves focus on
  };
  const attention = notices.some((n) => n.attention);
  const Icon = attention ? AlertTriangle : Info;
  const more = notices.length - 1;

  return (
    <div className="rounded-lg border border-slate-200 bg-white/70 px-3 py-1 text-xs text-slate-600">
      <div className="flex items-center gap-2">
        <Icon className={`h-3.5 w-3.5 shrink-0 ${attention ? "text-amber-600" : "text-slate-400"}`} aria-hidden="true" />
        {/* Only the notice text is announced, not the Details button. */}
        <span role="status" className="min-w-0 flex-1 truncate" title={notices[0].text}>
          {notices[0].text}
          {more > 0 && !open ? <span className="text-slate-500"> · {more} more</span> : null}
        </span>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((v) => !v)}
          className="flex shrink-0 items-center gap-0.5 rounded-sm px-1 py-0.5 font-semibold text-slate-700 hover:text-slate-950 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600"
        >
          {open ? <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" /> : <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />}
          {open ? "Hide details" : "Details"}
        </button>
        {dismissKey != null ? (
          <button
            type="button"
            onClick={dismiss}
            aria-label="Hide these notices for this session"
            title="Hide these notices for this session"
            className="shrink-0 rounded-sm p-0.5 text-slate-500 hover:text-slate-900 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600"
          >
            <X className="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        ) : null}
      </div>
      {open ? (
        <ul id={listId} className="mt-1 space-y-0.5 border-t border-slate-100 pb-0.5 pl-5.5 pt-1">
          {notices.map((n) => (
            <li key={n.key} className={n.attention ? "text-amber-800" : undefined}>
              {n.text}
              {n.rfis?.length ? (
                <ul aria-label={n.text} className="mt-0.5 mb-1 flex flex-wrap gap-x-1.5 gap-y-1">
                  {n.rfis.map((r) => (
                    <li key={r.id}>
                      {onOpenRfi ? (
                        <button
                          type="button"
                          onClick={() => onOpenRfi(r)}
                          title={r.title || undefined}
                          className="rounded-sm px-1 py-0.5 font-medium tabular-nums text-sky-800 underline decoration-sky-300 underline-offset-2 hover:text-sky-950 focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600"
                        >
                          {ui.noun} {r.number || "without a number"}
                        </button>
                      ) : (
                        <span className="tabular-nums">{ui.noun} {r.number || "without a number"}</span>
                      )}
                    </li>
                  ))}
                  {n.more > 0 ? <li className="px-1 py-0.5 text-slate-500">and {n.more} more</li> : null}
                </ul>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
