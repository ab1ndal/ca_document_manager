import { describe, it, expect } from "vitest";
import { buildNotices, isDisconnectedWarning } from "../notices.js";
import { coverageText, detailWaitingText, goneText, ungroupedText } from "../viewGroups.js";

const texts = (list) => list.map((n) => n.text);

describe("buildNotices", () => {
  it("nothing to say: empty list", () => {
    expect(buildNotices()).toEqual([]);
    expect(buildNotices({ warnings: [], historyUnread: 0, detailWaiting: 0 })).toEqual([]);
  });

  it("drops the sync's 'details pending' warning when the detailWaiting notice says the same", () => {
    const list = buildNotices({ warnings: ["details pending for 3993 RFIs"], historyUnread: 4, detailWaiting: 3993 });
    expect(texts(list)).toEqual([coverageText(4), detailWaitingText(3993)]);
    expect(list.every((n) => !n.attention)).toBe(true);
  });

  it("keeps 'details pending' (as information) when there is no detailWaiting notice", () => {
    const list = buildNotices({ warnings: ["details pending for 12 RFIs"] });
    expect(list).toEqual([{ key: "w:details pending for 12 RFIs", text: "details pending for 12 RFIs", attention: false }]);
  });

  it("leaves a disconnected warning to its own banner", () => {
    expect(buildNotices({ warnings: ["ACC disconnected — ask an admin"] })).toEqual([]);
    expect(isDisconnectedWarning("ACC disconnected — ask an admin")).toBe(true);
    expect(isDisconnectedWarning("Sync is stale — data may be out of date")).toBe(false);
  });

  it("sync warnings need attention and come first; repeated text shows once", () => {
    const stale = "Sync is stale — data may be out of date";
    const list = buildNotices({
      warnings: [stale, stale, "  "],
      historyUnread: 1,
      goneFromAcc: 2,
      ungrouped: 3,
      detailWaiting: 5,
    });
    expect(texts(list)).toEqual([stale, coverageText(1), goneText(2), ungroupedText(3), detailWaitingText(5)]);
    expect(list[0].attention).toBe(true);
    expect(list.slice(1).some((n) => n.attention)).toBe(false);
    expect(new Set(list.map((n) => n.key)).size).toBe(list.length);
  });
});
