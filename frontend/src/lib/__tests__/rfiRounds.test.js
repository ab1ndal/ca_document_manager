// Reopened RFIs listed as one row per review round (plan 2026-12-09-rfi-review-rounds, Task 7):
// row names, the Find / link round, the panel's round helpers, decisions moving every round row
// of an RFI together, the managers' notice, dashboard links, carry-forward words and the INC 3
// log's round order. An RFI never reopened carries no round keys and reads as before.
import { describe, it, expect } from "vitest";
import {
  KIND_UI,
  isEarlierRound,
  isSuperseded,
  legendFor,
  numberLabel,
  roundHint,
  roundRowKey,
  rowTint,
  splitRound,
} from "../itemKinds.js";
import { statusLabel } from "../labels.js";
import { findQuery, readItemParam, searchWithItem } from "../findItem.js";
import { CURRENT_ROUND, latestNyaRound, previousNyaRound, responsesByRound, roundOfDetail, roundStartText, roundsNewestFirst } from "../rfiDetail.js";
import { viewReducer, initialViewState } from "../viewState.js";
import { buildNotices, roundsUnconfirmedText } from "../notices.js";
import { rfiLink } from "../dashboard.js";
import { carriedText, carryButtonText, carryErrorText } from "../internalColumnsPanel.js";
import { buildInc3LogRows } from "../inc3LogExport.js";
import { buildSheets } from "../exportSheets.js";

const RFI = KIND_UI.rfi;
const round = (n, count, extra = {}) => ({
  id: n === 1 ? "abc" : `abc~${n}`,
  rfiId: "abc",
  customIdentifier: "4487.1",
  round: n,
  roundCount: count,
  isCurrentRound: n === count,
  ...extra,
});

describe("round rows: names and marks", () => {
  it("numberLabel names a later round as the server does; round 1 and plain RFIs as before", () => {
    expect(numberLabel({ customIdentifier: "4487.1" }, RFI)).toBe("4487.1");
    expect(numberLabel(round(1, 3), RFI)).toBe("4487.1");
    expect(numberLabel(round(2, 3), RFI)).toBe("4487.1 (reopened)");
    expect(numberLabel(round(3, 3), RFI)).toBe("4487.1 (reopened 2)");
    expect(numberLabel({ round: 2 }, RFI)).toBe("No number (reopened)");
    expect(numberLabel({}, RFI)).toBe("");
  });

  it("isEarlierRound only on an RFI round row the server marks earlier; isSuperseded unchanged", () => {
    expect(isEarlierRound(round(1, 2))).toBe(true);
    expect(isEarlierRound(round(2, 2))).toBe(false);
    expect(isEarlierRound({ customIdentifier: "1" })).toBe(false);
    expect(isEarlierRound({ isCurrentRevision: false, revision: 0 })).toBe(false);
    expect(isSuperseded(round(1, 2))).toBe(false);
  });

  it("roundHint places the round; status word, tint and legend for earlier rounds", () => {
    expect(roundHint(round(1, 2))).toBe("Earlier round · 1 of 2");
    expect(roundHint(round(2, 2))).toBe("Round 2 of 2");
    expect(roundHint({ customIdentifier: "1" })).toBe("");
    expect(statusLabel("earlierRound")).toBe("Earlier round");
    expect(rowTint("rfi", { status: "earlierRound" })).toEqual({ background: "#f1f5f9" });
    expect(legendFor(RFI, [round(2, 2)])).toBe(RFI.legend);
    expect(legendFor(RFI, [round(1, 2), round(2, 2)]).map((l) => l.label).at(-1)).toMatch(/^Earlier round/);
    expect(legendFor(KIND_UI.submittal, [round(1, 2)])).toBe(KIND_UI.submittal.legend);
  });

  it("roundRowKey is the server's rule; never for bad input", () => {
    expect(roundRowKey("abc", 1)).toBe("abc");
    expect(roundRowKey("abc", 3)).toBe("abc~3");
    expect(roundRowKey("abc~2", 3)).toBeNull();
    expect(roundRowKey("abc", 0)).toBeNull();
    expect(roundRowKey("", 2)).toBeNull();
  });
});

describe("Find and links", () => {
  it("splitRound reads 'round N' and the row's own name", () => {
    expect(splitRound("4487.1 round 2")).toEqual({ number: "4487.1", round: 2 });
    expect(splitRound("4487.1 Round3")).toEqual({ number: "4487.1", round: 3 });
    expect(splitRound("4487.1 (reopened)")).toEqual({ number: "4487.1", round: 2 });
    expect(splitRound("04487.1 (reopened 2)")).toEqual({ number: "04487.1", round: 3 });
    expect(splitRound("4487.1")).toEqual({ number: "4487.1", round: null });
    expect(splitRound("4487-round2")).toEqual({ number: "4487-round2", round: null });
    expect(splitRound("round 2")).toEqual({ number: "round 2", round: null });
  });

  it("?rfi=&round= round-trips through Find; round 1 has no parameter; submittals unchanged", () => {
    const search = searchWithItem("?project=p", "4487.1", "rfi", null, 2);
    expect(search).toBe("?project=p&rfi=4487.1&round=2");
    expect(readItemParam(search, "rfi")).toBe("4487.1 round 2");
    expect(findQuery(readItemParam(search, "rfi"), "rfi")).toEqual({ number: "4487.1", revision: null, round: 2 });
    expect(searchWithItem(search, "4487.1", "rfi", null, 1)).toBe("?project=p&rfi=4487.1");
    expect(searchWithItem(search, "", "rfi")).toBe("?project=p");
    expect(readItemParam("?rfi=4487.1&round=1", "rfi")).toBe("4487.1");
    expect(readItemParam("?rfi=4487.1&round=x", "rfi")).toBe("4487.1");
    expect(findQuery("4487.1", "rfi")).toEqual({ number: "4487.1", revision: null });
    expect(searchWithItem("", "033100-01", "submittal", 2, 5)).toBe("?submittal=033100-01&rev=2");
  });

  it("dashboard links open a later round's row; plain numbers as before", () => {
    expect(rfiLink("p1", "0101")).toBe("?project=p1&rfi=0101&show=all");
    expect(rfiLink("p1", "04487.1 (reopened)")).toBe("?project=p1&rfi=04487.1&round=2&show=all");
    expect(rfiLink("p1", "04487.1 (reopened 2)")).toBe("?project=p1&rfi=04487.1&round=3&show=all");
  });
});

describe("detail panel helpers", () => {
  const rounds = [
    { round: 1, label: "4487.1", startedAt: null, endsAt: "2026-09-08T16:00:00Z", receivedByNyaAt: "2026-08-24T16:00:00Z", nyaPart: true, isCurrent: false },
    { round: 2, label: "4487.1 (reopened)", startedAt: "2026-09-08T16:00:00Z", endsAt: null, receivedByNyaAt: "2026-09-08T16:00:00Z", nyaPart: true, isCurrent: true },
  ];

  it("rounds newest first, by number, and the reopen date", () => {
    expect(roundsNewestFirst(rounds).map((r) => r.round)).toEqual([2, 1]);
    expect(roundsNewestFirst(null)).toEqual([]);
    expect(roundOfDetail(rounds, 2).label).toBe("4487.1 (reopened)");
    expect(roundOfDetail(rounds, 5)).toBeNull();
    expect(roundStartText(rounds[0])).toBe("");
    expect(roundStartText(rounds[1])).toBe("Reopened 09/08/2026");
  });

  it("responses split by createdAt into [startedAt, endsAt); untimed ones go to the current round", () => {
    const responses = [
      { id: "r1", createdAt: "2026-08-26T16:00:00Z", text: "NMA required" },
      { id: "r2", createdAt: "2026-09-08T16:00:00Z", text: "No NMA required" },
      { id: "r3", text: "no time" },
    ];
    const by = responsesByRound(responses, rounds);
    expect(by.get(1).map((r) => r.id)).toEqual(["r1"]);
    expect(by.get(2).map((r) => r.id).sort()).toEqual(["r2", "r3"]);
  });

  it("carry-forward source: the highest earlier round NYA took part in", () => {
    expect(previousNyaRound(rounds, 2).round).toBe(1);
    expect(previousNyaRound(rounds, 1)).toBeNull();
    const three = [...rounds, { round: 3, nyaPart: true }];
    expect(previousNyaRound(three, 3).round).toBe(2);
    expect(previousNyaRound([{ ...rounds[0], nyaPart: false }, rounds[1]], 2)).toBeNull();
  });

  it("carry-forward words name the round", () => {
    expect(carryButtonText({ round: 1 })).toBe("Copy empty NYA fields from round 1");
    expect(carryButtonText(2)).toBe("Copy empty NYA fields from rev 2");
    expect(carriedText({ copied: [{}, {}], skippedFilled: 1, fromRound: 1 })).toBe("Copied 2 NYA values from round 1 (1 already filled).");
    expect(carriedText({ copied: [], fromRound: 1 })).toBe("Round 1 has no NYA values to copy.");
    expect(carriedText({ copied: [{}], fromRevision: 0 })).toBe("Copied 1 NYA value from rev 0.");
    expect(carryErrorText({ body: { error: "no_previous_round" } })).toMatch(/earlier review round of this RFI/);
    expect(carryErrorText({ body: { error: "not_in_view" } }, { round: true })).toMatch(/review round/);
  });
});

describe("decisions move every round row of the RFI", () => {
  const loaded = () => {
    const data = {
      items: [round(2, 2, { decision: null }), { id: "z", customIdentifier: "1", decision: null }],
      review: [round(1, 2, { decision: null })],
      rejected: [],
      counts: { items: 2, review: 1, rejected: 0 },
    };
    const s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "INC 3" });
    return viewReducer(s, { type: "load/success", reqId: 1, data });
  };

  it("optimistic and settled: the sibling takes the decision and lands in the same bucket", () => {
    let s = loaded();
    const g = s.viewGen;
    s = viewReducer(s, { type: "decide/optimistic", rfiId: "abc~2", decision: "rejected", bucket: "rejected", viewGen: g });
    expect(s.data.rejected.map((r) => r.id).sort()).toEqual(["abc", "abc~2"]);
    expect(s.data.rejected.every((r) => r.decision === "rejected")).toBe(true);
    expect(s.data.items.map((r) => r.id)).toEqual(["z"]);
    s = viewReducer(s, {
      type: "decide/settled",
      rfiId: "abc~2",
      row: round(2, 2, { decision: "rejected", decisionVersion: 4 }),
      bucket: "rejected",
      viewGen: g,
    });
    const sib = s.data.rejected.find((r) => r.id === "abc");
    expect(sib.decisionVersion).toBe(4);
    expect(sib.round).toBe(1);
    expect(s.data.counts.rejected).toBe(2);
    expect(s.data.counts.review).toBe(0);
  });

  it("a row without rfiId moves alone", () => {
    let s = loaded();
    s = viewReducer(s, { type: "decide/optimistic", rfiId: "z", decision: "rejected", bucket: "rejected", viewGen: s.viewGen });
    expect(s.data.rejected.map((r) => r.id)).toEqual(["z"]);
    expect(s.data.review.map((r) => r.id)).toEqual(["abc"]);
  });
});

describe("notices, exports", () => {
  it("roundsUnconfirmed is a quiet notice in words (RFIs only)", () => {
    expect(roundsUnconfirmedText(1)).toBe(
      "1 reopened RFI is kept in With NYA now until its new round is confirmed from the ACC activity log."
    );
    expect(roundsUnconfirmedText(1200)).toBe(
      "1,200 reopened RFIs are kept in With NYA now until their new round is confirmed from the ACC activity log."
    );
    const out = buildNotices({ roundsUnconfirmed: 2 });
    expect(out).toEqual([{ key: "roundsUnconfirmed", text: roundsUnconfirmedText(2), attention: false }]);
    expect(buildNotices({ roundsUnconfirmed: 0 })).toEqual([]);
    expect(buildNotices({ roundsUnconfirmed: 2, kind: "submittal" })).toEqual([]);
  });

  it("view export names a later round row; plain rows unchanged", () => {
    const fields = [{ key: "customIdentifier", label: "RFI #", enabled: true, order: 1 }];
    const [sheet] = buildSheets({ items: [round(1, 2), round(2, 2), { id: "z", customIdentifier: "0101" }] }, fields);
    expect(sheet.rows.map((r) => r.customIdentifier)).toEqual(["4487.1", "4487.1 (reopened)", "0101"]);
  });

  it("INC 3 log: an RFI's rounds next to each other, older first", () => {
    const log = (n) => ({ "RFI Number": n });
    const rows = buildInc3LogRows([
      { id: "abc~3", round: 3, inc3Log: log("4487.1 (reopened 2)") },
      { id: "x", inc3Log: log("4487.2") },
      { id: "abc~2", round: 2, inc3Log: log("4487.1 (reopened)") },
      { id: "y", inc3Log: log("100") },
      { id: "abc", round: 1, inc3Log: log("4487.1") },
    ]);
    expect(rows.map((r) => r.number)).toEqual(["100", "4487.1", "4487.1 (reopened)", "4487.1 (reopened 2)", "4487.2"]);
  });
});

describe("opening a reopened RFI by number without a round", () => {
  it("targets the newest round NYA took part in, not round 1", () => {
    const rounds = [
      { round: 1, nyaPart: true },
      { round: 2, nyaPart: true },
      { round: 3, nyaPart: false },
    ];
    expect(CURRENT_ROUND).toBe("current");
    expect(latestNyaRound(rounds).round).toBe(2);
    expect(latestNyaRound([])).toBeNull();
    expect(latestNyaRound(null)).toBeNull();
  });
});
