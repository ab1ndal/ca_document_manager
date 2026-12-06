import React, { useEffect, useId, useMemo, useState } from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { createTryIt, tryItErrorText, tryItText } from "@/lib/views";
import { cn } from "@/lib/utils";
import { useItemKind } from "@/hooks/useItemKind";
import { DEFAULT_KIND } from "@/lib/itemKinds";

/*
 * Try it: what a condition would match, beside its editor. Posts `body` to /conditions/try
 * 400 ms after the last change (createTryIt: aborts the previous request, ignores late
 * replies) and words the reply with tryItText. Never blocks typing: while a new answer is on
 * its way the last one stays, dimmed.
 *
 *   api     project-scoped api wrapper (api.forProject(id)); tests pass a mock with `post`
 *   target  "filter" | "base" | "scope" | "received" | "highlight" (wording only; the body
 *           carries it to the server)
 *   body    the request body ({kind, target, condition | baseFilter, viewId?}); null = nothing
 *           to try yet (e.g. the editor still has errors)
 *   idleText what to say while there is nothing to try
 */
export default function TryItPanel({
  api,
  target,
  body,
  title = "Try it",
  idleText,
  className,
}) {
  const ui = useItemKind();
  const idle = idleText ?? `Add a condition to see which ${ui.countMany} it matches.`;
  const headingId = useId();
  const tryIt = useMemo(() => (api ? createTryIt(api) : null), [api]);
  const key = body ? JSON.stringify(body) : "";
  const [reply, setReply] = useState({ key: "", result: null, error: null });

  useEffect(() => () => tryIt?.cancel(), [tryIt]);

  useEffect(() => {
    if (!tryIt) return;
    if (!key) {
      tryIt.cancel();
      return;
    }
    tryIt.run(JSON.parse(key), ({ result, error }) => setReply({ key, result: result ?? null, error: error ?? null }));
  }, [tryIt, key]);

  const hasReply = reply.result != null || reply.error != null;
  const waiting = !!key && reply.key !== key;
  const text = reply.result ? tryItText(reply.result, target, ui.kind) : null;
  const errorLines = reply.error ? tryItErrorText(reply.error) : null;

  return (
    <section
      aria-labelledby={headingId}
      aria-busy={waiting || undefined}
      className={cn("flex flex-col gap-3 rounded-xl border border-slate-200 bg-slate-50/70 px-4 py-3.5", className)}
    >
      <div className="flex items-center justify-between gap-3">
        <h4 id={headingId} className="text-sm font-semibold text-slate-900">
          {title}
        </h4>
        {waiting ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            <Loader2 className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" aria-hidden="true" />
            {hasReply ? "Updating…" : "Checking…"}
          </span>
        ) : null}
      </div>

      <div aria-live="polite" className={cn("flex flex-col gap-3 transition-opacity duration-150", waiting && hasReply && "opacity-55")}>
        {!key ? (
          <p className="text-sm text-slate-500">{idle}</p>
        ) : !hasReply ? null : errorLines ? (
          <ul className="flex flex-col gap-1 text-sm text-rose-800">
            {errorLines.map((line, i) => (
              <li key={i} className="flex items-start gap-1.5">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="text-pretty">{line}</span>
              </li>
            ))}
          </ul>
        ) : (
          <TryItResult text={text} />
        )}
      </div>
    </section>
  );
}

function TryItResult({ text }) {
  const ui = useItemKind();
  const facts = [text.split, text.delta, text.pending].filter(Boolean);
  return (
    <>
      <div>
        <p className="text-lg font-semibold tracking-tight text-slate-900 tabular-nums">{text.headline}</p>
        {facts.length ? <p className="mt-0.5 text-sm text-slate-600 tabular-nums">{facts.join(" · ")}</p> : null}
      </div>
      {text.errors.length ? (
        <ul className="flex flex-col gap-1 text-sm text-amber-900">
          {text.errors.map((line, i) => (
            <li key={i} className="flex items-start gap-1.5">
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span className="text-pretty">{line}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {text.examples.length ? (
        <div>
          <p className="mb-1.5 text-xs font-medium text-slate-500">
            {text.examples.length === 1 ? "Example" : `${text.examples.length} examples`}
          </p>
          <ol className="divide-y divide-slate-200 overflow-hidden rounded-lg border border-slate-200 bg-white">
            {text.examples.map((e) => (
              <li key={e.key} className="px-3 py-2">
                <p className="flex min-w-0 gap-2 text-sm">
                  <span className="shrink-0 font-medium text-slate-900 tabular-nums">{e.number ? `#${e.number}` : ui.kind === DEFAULT_KIND ? ui.noun : ui.noNumber}</span>
                  <span className="min-w-0 truncate text-slate-700" title={e.title || undefined}>
                    {e.title || "Untitled"}
                  </span>
                </p>
                {e.why ? <p className="mt-0.5 text-xs text-pretty text-slate-500">{e.why}</p> : null}
              </li>
            ))}
          </ol>
        </div>
      ) : null}
    </>
  );
}
