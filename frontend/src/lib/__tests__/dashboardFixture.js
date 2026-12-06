// A dashboard payload (GET /dashboard) for the dashboard tests.
export const PAYLOAD = {
  generatedAt: "2026-12-04T20:03:00+00:00",
  today: "2026-12-04",
  weeks: 26,
  scope: { view: null },
  dataAsOf: "2026-12-04T20:00:00+00:00",
  warnings: [],
  window: {
    start: "2026-06-08", received: 53, answered: 47, awaiting: 4, movedOn: 6, tooRecent: 9, answeredRate: 0.72,
    onTime: { onTime: 34, late: 8, noDueDate: 5, rate: 0.8095 },
  },
  responseTime: { respondedInWindow: 38, responses: 38, medianDays: 4, p90Days: 11 },
  series: {
    unit: "week",
    points: [
      { start: "2026-11-23", received: 3, answered: 2, medianDays: 3, responses: 2, onTime: 1, late: 1, partial: false },
      { start: "2026-11-30", received: 1, answered: 0, medianDays: null, responses: 0, onTime: 0, late: 0, partial: true },
    ],
  },
  now: {
    withNyaNow: 43, projectWithNyaNow: 43, awaitingNya: 31,
    answeredWaitingOnOthers: { count: 12, numbers: ["0200"], more: 0 },
    byRole: { assignee: 20, coReviewer: 11, both: 0, unknown: 0 },
    overdue: 3, dueToday: 2, dueSoon: 7, noDueDate: 1, oldestAgeDays: 22,
    aging: { "0-2": 10, "3-5": 8, "6-10": 6, "11-20": 4, "21+": 2, unknown: 1 },
  },
  open: [
    { number: "0101", title: "Beam", awaiting: true, nyaRole: "assignee", waitingSince: "2026-11-01T10:00:00+00:00", ageDays: 22, bucket: "21+", due: "2026-11-20", overdue: true, dueToday: false, dueSoon: false, assignees: ["NYA (assignee)"] },
    { number: "0200", title: "Slab", awaiting: false, nyaRole: "co_reviewer", waitingSince: null, ageDays: null, bucket: null, due: null, overdue: false, dueToday: false, dueSoon: false, assignees: ["Acme"] },
  ],
  byAssignee: { label: "Who holds it in ACC", rows: [{ label: "NYA (assignee)", awaitingNya: 1, answeredWaitingOnOthers: 0, overdue: 1, oldestAgeDays: 22, rfis: { count: 1, numbers: ["0101"], more: 0 } }], total: {} },
  dataQuality: {
    historyUnread: { count: 0, numbers: [], more: 0 },
    noReceivedDate: { count: 2, numbers: ["0300", "0301"], more: 0 },
    waitingSinceEstimated: { count: 1, numbers: ["0101"], more: 0 },
  },
};
