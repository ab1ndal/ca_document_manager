import React, { useId, useState } from "react";
import { formatDuration, routesByP95 } from "@/lib/admin";
import { cn } from "@/lib/utils";
import { Section, Stat, StatTable, Unreadable } from "./parts";

const WINDOWS = [["hour", "Last hour"], ["start", "Since start"]];
const VIEW_KINDS = [["hit", "Cached"], ["incremental", "Incremental"], ["full", "Full rebuild"], ["other", "Other"]];
const ms = (key) => (r) => formatDuration(r[key]);

/** Two-way switch (radio buttons) for the request window. */
function WindowSwitch({ value, onChange }) {
  const labelId = useId();
  return (
    <div className="flex items-center gap-2">
      <span id={labelId} className="text-xs text-slate-600">Show</span>
      <div role="radiogroup" aria-labelledby={labelId} className="inline-flex gap-0.5 rounded-md border border-nya-rule bg-slate-50 p-0.5">
        {WINDOWS.map(([key, label]) => {
          const on = key === value;
          return (
            <button
              key={key}
              type="button"
              role="radio"
              aria-checked={on}
              onClick={() => onChange(key)}
              className={cn(
                "rounded px-2.5 py-1 text-xs font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-nya-ink",
                on ? "bg-white text-slate-900 shadow-[0_1px_2px_rgb(20_40_20/0.08)]" : "text-slate-600 hover:text-slate-900",
              )}
            >
              {label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** Per-route request times (server total, gzip included), slowest p95 first. */
export function RequestsSection({ process }) {
  const [span, setSpan] = useState("hour");
  const rows = process?.error ? [] : routesByP95(process?.routes || [], span);
  return (
    <Section
      title="Requests"
      note="Server total (incl. compression): from the request coming in to the last byte sent"
      actions={<WindowSwitch value={span} onChange={setSpan} />}
    >
      {process?.error ? <Unreadable /> : (
        <StatTable
          caption="Requests per route"
          columns={[
            { key: "route", label: "Route", render: (r) => `${r.method} ${r.route}` },
            { key: "n", label: "Requests", num: true },
            { key: "errors", label: "Errors", num: true },
            { key: "p50", label: "p50", num: true, render: ms("p50_ms") },
            { key: "p95", label: "p95", num: true, render: ms("p95_ms") },
            { key: "p99", label: "p99", num: true, render: ms("p99_ms") },
          ]}
          rows={rows}
          empty={span === "hour" ? "No requests in the last hour." : "No requests since the server started."}
        />
      )}
    </Section>
  );
}

/** View group builds by how they were answered (from the cache, incrementally, from scratch). */
export function ViewBuildsSection({ process }) {
  const views = process?.views || {};
  const rows = VIEW_KINDS.filter(([k]) => views[k]?.n).map(([k, label]) => ({ label, ...views[k] }));
  return (
    <Section title="View builds" note="View build: building one view group on the server, before it is sent">
      {process?.error ? <Unreadable /> : (
        <StatTable
          caption="View builds"
          columns={[
            { key: "label", label: "How" },
            { key: "n", label: "Builds", num: true },
            { key: "p50", label: "p50", num: true, render: ms("p50_ms") },
            { key: "p95", label: "p95", num: true, render: ms("p95_ms") },
          ]}
          rows={rows}
          empty="No view built since the server started."
        />
      )}
    </Section>
  );
}

/** What people's browsers reported: errors and how long a view took to show. */
export function BrowserSection({ process }) {
  const c = process?.client || {};
  const vl = c.view_load || {};
  return (
    <Section title="Browser" note="Reported by people's browsers">
      {process?.error ? <Unreadable /> : (
        <dl className="grid grid-cols-2 gap-4 px-4 py-3 sm:grid-cols-4 lg:grid-cols-8">
          <Stat label="Errors, last hour" value={c.errors_hour ?? 0} />
          <Stat label="Errors since start" value={c.errors ?? 0} />
          <Stat label="Reports dropped" value={c.dropped ?? 0} />
          <Stat label="View loads" value={vl.n ?? 0} />
          <Stat label="View load p50" value={formatDuration(vl.p50_ms)} />
          <Stat label="View load p95" value={formatDuration(vl.p95_ms)} />
          <Stat label="View load p99" value={formatDuration(vl.p99_ms)} />
          <Stat label="Retried after a timeout" value={vl.retried ?? 0} />
        </dl>
      )}
    </Section>
  );
}
