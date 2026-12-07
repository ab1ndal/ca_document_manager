import React, { useEffect, useId, useState } from "react";
import { DASH, formatCount, pointLabel, pointLongLabel } from "@/lib/dashboard";

// Categorical slots 1 and 2 of the dataviz reference palette (blue, orange), checked with
// validate_palette.js --mode light: adjacent CVD dE 26.6, normal-vision dE 35.2. Orange sits
// under 3:1 on white, so both lines carry direct end labels, a legend and the table view.
// Labels and values stay in text inks; only the marks wear the series colour.
const SERIES_COLORS = { received: "#257de0", answered: "#f47230" };
const SERIES_NAMES = { received: "Received", answered: "Answered" };
const W = 640;
const H = 220;
const PAD = { l: 32, r: 76, t: 12, b: 28 };
const NARROW_POINTS = 13;
const LABEL_GAP = 13;

export function ShowAsTable({ pressed, onToggle }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onToggle}
      className="shrink-0 rounded-md border border-slate-200 px-2 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-sky-600"
    >
      Show as table
    </button>
  );
}

function useWide(query = "(min-width: 640px)") {
  const get = () => (typeof window !== "undefined" && window.matchMedia ? window.matchMedia(query).matches : true);
  const [wide, setWide] = useState(get);
  useEffect(() => {
    if (!window.matchMedia) return undefined;
    const mq = window.matchMedia(query);
    const on = () => setWide(mq.matches);
    mq.addEventListener?.("change", on);
    return () => mq.removeEventListener?.("change", on);
  }, [query]);
  return wide;
}

/** End-label baseline per series: at its last value, pushed apart when the two would overlap. */
function endLabelYs(ends, top, bottom) {
  const sorted = [...ends].sort((a, b) => a.y - b.y);
  if (sorted.length === 2 && sorted[1].y - sorted[0].y < LABEL_GAP) {
    const mid = (sorted[0].y + sorted[1].y) / 2;
    sorted[0].y = mid - LABEL_GAP / 2;
    sorted[1].y = mid + LABEL_GAP / 2;
  }
  const first = sorted[0]?.y ?? top;
  const lastY = sorted[sorted.length - 1]?.y ?? bottom;
  const shift = Math.max(0, top - first) - Math.max(0, lastY - bottom);
  return Object.fromEntries(sorted.map((e) => [e.key, e.y + shift]));
}

/** Received vs answered per week (or month), crosshair tooltip, dashed partial point. */
export default function SeriesLines({ series, weeks }) {
  const titleId = useId();
  const [table, setTable] = useState(false);
  const [hover, setHover] = useState(null);
  const wide = useWide();
  const unit = series?.unit === "month" ? "month" : "week";
  const allPoints = series?.points || [];
  const clipped = !wide && allPoints.length > NARROW_POINTS;
  const points = clipped ? allPoints.slice(-NARROW_POINTS) : allPoints;
  const received = allPoints.reduce((s, p) => s + (p.received || 0), 0);
  const answeredKnown = allPoints.some((p) => p.answered != null);
  const answered = allPoints.reduce((s, p) => s + (p.answered || 0), 0);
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
  const step = Math.max(1, Math.ceil(n / (clipped ? 4 : 7)));
  const onMove = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    const i = Math.round(((px - PAD.l) / (W - PAD.l - PAD.r)) * (n - 1));
    setHover(Math.min(Math.max(i, 0), last));
  };
  const lines = ["received", "answered"].filter((k) => k === "received" || answeredKnown);
  const hp = hover != null ? points[hover] : null;
  const lp = points[last];
  const labelY = endLabelYs(
    lines.filter((k) => lp && lp[k] != null).map((k) => ({ key: k, y: y(lp[k]) + 4 })),
    PAD.t + 8,
    H - PAD.b
  );

  return (
    <figure className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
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
            <span className="inline-block h-0.5 w-4 rounded-full" style={{ background: SERIES_COLORS[k] }} />
            {SERIES_NAMES[k]}
          </span>
        ))}
      </div>
      {clipped && !table ? (
        <p className="mt-1 text-xs text-slate-600">
          Last {NARROW_POINTS} {unit}s shown (wider screen for more) ·{" "}
          <button
            type="button"
            onClick={() => setTable(true)}
            className="rounded-sm font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-sky-600"
          >
            all in the table
          </button>
        </p>
      ) : null}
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
              {allPoints.map((p) => (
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
            onPointerMove={onMove}
            onPointerDown={onMove}
            onPointerLeave={() => setHover(null)}
            className="block touch-pan-y"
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
                <text key={p.start} x={x(i)} y={H - 8} textAnchor={i === last ? "end" : i === 0 ? "start" : "middle"} fontSize="10" fill="#64748b">
                  {pointLabel(p.start, unit, p.partial)}
                </text>
              ) : null
            )}
            {hp ? <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={H - PAD.b} stroke="#94a3b8" strokeDasharray="2 2" /> : null}
            {lines.map((k) => {
              const prev = points[last - 1];
              return (
                <g key={k}>
                  <path d={path(k, last)} fill="none" stroke={SERIES_COLORS[k]} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" />
                  {prev && lp && prev[k] != null && lp[k] != null ? (
                    <path
                      d={`M${x(last - 1)},${y(prev[k])} L${x(last)},${y(lp[k])}`}
                      fill="none"
                      stroke={SERIES_COLORS[k]}
                      strokeWidth="2"
                      strokeDasharray={lp.partial ? "4 3" : undefined}
                    />
                  ) : null}
                  {hp && hp[k] != null ? (
                    <circle cx={x(hover)} cy={y(hp[k])} r="4" fill={SERIES_COLORS[k]} stroke="#fff" strokeWidth="2" />
                  ) : null}
                  {lp && lp[k] != null ? (
                    <>
                      <circle cx={x(last)} cy={y(lp[k])} r="4" fill={lp.partial ? "#fff" : SERIES_COLORS[k]} stroke={SERIES_COLORS[k]} strokeWidth="2" />
                      <text x={x(last) + 8} y={labelY[k]} fontSize="11" fill="#334155">
                        {SERIES_NAMES[k]}
                      </text>
                    </>
                  ) : null}
                </g>
              );
            })}
          </svg>
          {hp ? (
            <div
              aria-hidden="true"
              className="pointer-events-none absolute top-2 max-w-[16rem] rounded-md border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 shadow-sm"
              style={
                x(hover) / W > 0.5
                  ? { right: `${Math.max(100 - (x(hover) / W) * 100 + 2, 0)}%` }
                  : { left: `${(x(hover) / W) * 100 + 2}%` }
              }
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
