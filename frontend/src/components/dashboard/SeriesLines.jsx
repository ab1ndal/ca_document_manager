import React, { useId, useState } from "react";
import { DASH, formatCount, pointLabel, pointLongLabel } from "@/lib/dashboard";

// Two series on a light ground: neutral slate for what came in, teal for NYA's answers
// (lightness differs well beyond the CVD threshold, so the pair also reads in greyscale).
const SERIES_COLORS = { received: "#64748b", answered: "#0f766e" };
const W = 640;
const H = 220;
const PAD = { l: 32, r: 76, t: 12, b: 28 };

export function ShowAsTable({ pressed, onToggle }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onToggle}
      className="rounded-md border border-slate-200 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600"
    >
      Show as table
    </button>
  );
}

/** Received vs answered per week (or month), crosshair tooltip, dashed partial point. */
export default function SeriesLines({ series, weeks }) {
  const titleId = useId();
  const [table, setTable] = useState(false);
  const [hover, setHover] = useState(null);
  const unit = series?.unit === "month" ? "month" : "week";
  const points = series?.points || [];
  const received = points.reduce((s, p) => s + (p.received || 0), 0);
  const answeredKnown = points.some((p) => p.answered != null);
  const answered = points.reduce((s, p) => s + (p.answered || 0), 0);
  const summary = `Received ${received}, answered ${answeredKnown ? answered : DASH} in the last ${weeks} weeks`;
  const max = Math.max(1, ...points.map((p) => Math.max(p.received || 0, p.answered || 0)));
  const n = points.length;
  const x = (i) => PAD.l + (n <= 1 ? 0 : (i * (W - PAD.l - PAD.r)) / (n - 1));
  const y = (v) => PAD.t + (H - PAD.t - PAD.b) * (1 - v / max);
  const path = (key, upto) =>
    points
      .slice(0, upto)
      .map((p, i) => (p[key] == null ? null : `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[key]).toFixed(1)}`))
      .filter(Boolean)
      .join(" ");
  const last = n - 1;
  const step = Math.max(1, Math.ceil(n / 7));
  const onMove = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = Math.round(((px - PAD.l) / (W - PAD.l - PAD.r)) * (n - 1));
    setHover(Math.min(Math.max(i, 0), last));
  };
  const lines = ["received", "answered"].filter((k) => k === "received" || answeredKnown);
  const hp = hover != null ? points[hover] : null;

  return (
    <figure className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex items-start justify-between gap-3">
        <figcaption id={titleId}>
          <span className="block text-sm font-semibold text-slate-800">Received and answered</span>
          <span className="block text-xs text-slate-600">{summary}</span>
        </figcaption>
        <ShowAsTable pressed={table} onToggle={() => setTable((t) => !t)} />
      </div>
      <div className="mt-2 flex gap-4 text-xs text-slate-600" aria-hidden="true">
        {lines.map((k) => (
          <span key={k} className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-4" style={{ background: SERIES_COLORS[k] }} />
            {k === "received" ? "Received" : "Answered"}
          </span>
        ))}
      </div>
      {table ? (
        <div className="mt-3 max-h-80 overflow-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="text-xs text-slate-500">
              <tr>
                <th className="py-1 pr-3 font-medium">{unit === "month" ? "Month" : "Week"}</th>
                <th className="py-1 pr-3 font-medium">Received</th>
                <th className="py-1 pr-3 font-medium">Answered</th>
                <th className="py-1 pr-3 font-medium">Median business days</th>
                <th className="py-1 font-medium">Responses</th>
              </tr>
            </thead>
            <tbody>
              {points.map((p) => (
                <tr key={p.start} className="border-t border-slate-100">
                  <td className="py-1 pr-3">{pointLongLabel(p.start, unit)}{p.partial ? " (so far)" : ""}</td>
                  <td className="py-1 pr-3">{formatCount(p.received)}</td>
                  <td className="py-1 pr-3">{formatCount(p.answered)}</td>
                  <td className="py-1 pr-3">{formatCount(p.medianDays)}</td>
                  <td className="py-1">{formatCount(p.responses)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="relative mt-2">
          <svg
            viewBox={`0 0 ${W} ${H}`}
            width="100%"
            role="img"
            aria-labelledby={titleId}
            onMouseMove={onMove}
            onMouseLeave={() => setHover(null)}
            className="block"
          >
            {[0, 0.5, 1].map((f) => (
              <g key={f}>
                <line x1={PAD.l} x2={W - PAD.r} y1={y(max * f)} y2={y(max * f)} stroke="#e2e8f0" />
                <text x={PAD.l - 6} y={y(max * f) + 4} textAnchor="end" fontSize="10" fill="#64748b">
                  {Math.round(max * f)}
                </text>
              </g>
            ))}
            {points.map((p, i) =>
              i % step === 0 || i === last ? (
                <text key={p.start} x={x(i)} y={H - 8} textAnchor={i === last ? "end" : "middle"} fontSize="10" fill="#64748b">
                  {pointLabel(p.start, unit, p.partial)}
                </text>
              ) : null
            )}
            {lines.map((k) => {
              const lp = points[last];
              const prev = points[last - 1];
              return (
                <g key={k}>
                  <path d={path(k, last)} fill="none" stroke={SERIES_COLORS[k]} strokeWidth="2" />
                  {prev && lp && prev[k] != null && lp[k] != null ? (
                    <path
                      d={`M${x(last - 1)},${y(prev[k])} L${x(last)},${y(lp[k])}`}
                      fill="none"
                      stroke={SERIES_COLORS[k]}
                      strokeWidth="2"
                      strokeDasharray={lp.partial ? "4 3" : undefined}
                    />
                  ) : null}
                  {lp && lp[k] != null ? (
                    <>
                      <circle cx={x(last)} cy={y(lp[k])} r="3.5" fill={lp.partial ? "#fff" : SERIES_COLORS[k]} stroke={SERIES_COLORS[k]} strokeWidth="2" />
                      <text x={x(last) + 8} y={y(lp[k]) + (k === "received" ? -4 : 12)} fontSize="11" fill={SERIES_COLORS[k]}>
                        {k === "received" ? "Received" : "Answered"}
                      </text>
                    </>
                  ) : null}
                </g>
              );
            })}
            {hp ? <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H - PAD.b} stroke="#94a3b8" strokeDasharray="2 2" /> : null}
          </svg>
          {hp ? (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute top-2 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs shadow-sm"
              style={{ left: `${Math.min((x(hover) / W) * 100, 70)}%` }}
            >
              <p className="font-medium text-slate-800">{pointLongLabel(hp.start, unit)}{hp.partial ? " (so far)" : ""}</p>
              <p>Received {formatCount(hp.received)} · Answered {formatCount(hp.answered)}</p>
              <p>Median {formatCount(hp.medianDays)} business days · {formatCount(hp.responses)} responses</p>
            </div>
          ) : null}
        </div>
      )}
    </figure>
  );
}
