import React from "react";
import { DASH, dueColumnName, formatCount, formatDays, formatRate, onTimeLine } from "@/lib/dashboard";

const linkBtn =
  "rounded-sm font-medium text-sky-700 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-sky-600";

function Value({ children }) {
  const empty = children === DASH;
  return (
    <p className="text-3xl font-semibold tabular-nums text-slate-900" aria-label={empty ? "none" : undefined}>
      {children}
    </p>
  );
}

/** "12 business days" with the unit small, so the value fits a half-width tile at 375 px. */
function days(n) {
  const text = formatDays(n);
  if (text === DASH) return DASH;
  return (
    <>
      {n} <span className="text-sm font-medium text-slate-600">{text.slice(String(n).length + 1)}</span>
    </>
  );
}

function Tile({ label, value, children, onOpen, openLabel }) {
  const v = <Value>{value}</Value>;
  return (
    <div className="flex min-w-0 flex-col gap-1 rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
      <p className="text-sm font-medium text-slate-600">{label}</p>
      {onOpen ? (
        <button type="button" onClick={onOpen} aria-label={openLabel} className="w-fit text-left focus-visible:outline-2 focus-visible:outline-sky-600">
          {v}
        </button>
      ) : (
        v
      )}
      <div className="space-y-0.5 text-xs text-slate-600">{children}</div>
    </div>
  );
}

function Group({ title, children }) {
  return (
    <section aria-label={title}>
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h2>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">{children}</div>
    </section>
  );
}

/** "Right now" and "Last N weeks" tiles. `open(kind)` opens a side sheet (overdue, dueSoon, answeredWaiting). */
export default function KpiTiles({ data, scopeName, open }) {
  const now = data.now || {};
  const w = data.window || {};
  const rt = data.responseTime || {};
  const inView = !!data.scope?.view;
  const waiting = now.answeredWaitingOnOthers || { count: 0 };
  const roles = now.byRole || {};
  return (
    <div className="space-y-4">
      <Group title="Right now">
        <Tile label={inView ? `With NYA now in ${scopeName}` : "With NYA now"} value={formatCount(now.withNyaNow)}>
          {inView ? <p>of {formatCount(now.projectWithNyaNow)} across the project</p> : null}
          <p>
            {formatCount(now.awaitingNya)} awaiting NYA ·{" "}
            {waiting.count ? (
              <button type="button" className={linkBtn} onClick={() => open("answeredWaiting")}>
                {waiting.count} answered, waiting on others
              </button>
            ) : (
              "0 answered, waiting on others"
            )}
          </p>
          <p>
            NYA assignee {roles.assignee ?? 0} · co-reviewer {roles.coReviewer ?? 0}
            {roles.both ? ` · both ${roles.both}` : ""}
          </p>
        </Tile>
        <Tile label="Overdue" value={formatCount(now.overdue)} onOpen={now.overdue ? () => open("overdue") : null} openLabel="Show overdue RFIs">
          <p>
            Due today {now.dueToday ?? 0} ·{" "}
            <button type="button" className={linkBtn} onClick={() => open("dueSoon")}>
              next 5 business days {now.dueSoon ?? 0}
            </button>
          </p>
          <p>Awaiting NYA only, by the {dueColumnName(data.overdueBy)} date</p>
        </Tile>
        <Tile label="Oldest waiting" value={days(now.oldestAgeDays)}>
          <p>Awaiting NYA only</p>
        </Tile>
      </Group>
      <Group title={`Last ${data.weeks} weeks`}>
        <Tile label="Received" value={formatCount(w.received)}>
          <p>RFIs that came to NYA</p>
        </Tile>
        <Tile label="Answered" value={formatCount(w.answered)}>
          <p>of those, answered by NYA</p>
        </Tile>
        <Tile label="Median response" value={days(rt.medianDays)}>
          {rt.responses ? (
            <p>
              90% within {rt.p90Days ?? DASH} · from {rt.responses} response{rt.responses === 1 ? "" : "s"}
            </p>
          ) : (
            <p>No responses in this period</p>
          )}
        </Tile>
        <Tile label="On time" value={formatRate(w.onTime?.rate)}>
          <p>{onTimeLine(w.onTime, data.overdueBy)}</p>
        </Tile>
        <Tile label="Answered so far" value={formatRate(w.answeredRate)}>
          <p>
            of {formatCount(w.received)} received; {formatCount(w.tooRecent)} received in the last 5 business days still in
            progress; {formatCount(w.movedOn)} moved on without a NYA answer
          </p>
        </Tile>
      </Group>
    </div>
  );
}
