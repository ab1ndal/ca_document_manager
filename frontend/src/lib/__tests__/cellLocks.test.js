import { describe, it, expect } from "vitest";
import {
  cellKey, columnKey, editingLine, idlePhase, idleSecondsLeft, lockAnswerKind, lockFor, locksReducer,
  refusedToast, takenOverToast, TAKEN_OVER_BY_YOU,
} from "../cellLocks.js";

const lock = (extra = {}) => ({ columnId: "c1", itemId: "r1", name: "Maria Lopez", you: false, otherTab: false, ttlMs: 20000, lockId: "L1", ...extra });
const K = cellKey("r1", "nya:c1");

describe("cell lock state", () => {
  it("cellKey and columnKey match the rows' NYA keys", () => {
    expect(columnKey("c1")).toBe("nya:c1");
    expect(K).toBe("r1|nya:c1");
  });

  it("snapshot replaces every lock", () => {
    let s = locksReducer({}, { type: "lock", lock: lock({ itemId: "old" }), receivedAt: 0 });
    s = locksReducer(s, { type: "snapshot", locks: [lock(), lock({ itemId: "r2", lockId: "L2" })], receivedAt: 1000 });
    expect(Object.keys(s).sort()).toEqual([K, "r2|nya:c1"]);
    expect(s[K]).toMatchObject({ name: "Maria Lopez", key: "nya:c1", expiresAt: 21000 });
  });

  it("lock adds and renews with a fresh time", () => {
    let s = locksReducer({}, { type: "lock", lock: lock(), receivedAt: 1000 });
    s = locksReducer(s, { type: "lock", lock: lock(), receivedAt: 8000 });
    expect(s[K].expiresAt).toBe(28000);
  });

  it("unlock removes the lock with the same lockId", () => {
    const s = locksReducer({}, { type: "lock", lock: lock(), receivedAt: 0 });
    const out = locksReducer(s, { type: "unlock", unlock: { columnId: "c1", itemId: "r1", lockId: "L1", reason: "released" } });
    expect(out).toEqual({});
  });

  it("an unlock of an older (or another) lock keeps the newer one", () => {
    const s = locksReducer({}, { type: "lock", lock: lock({ lockId: "NEW" }), receivedAt: 0 });
    const out = locksReducer(s, { type: "unlock", unlock: { columnId: "c1", itemId: "r1", lockId: "OLD", reason: "released" } });
    expect(out).toBe(s);
  });

  it("an unlock of a cell with no lock changes nothing", () => {
    const s = {};
    expect(locksReducer(s, { type: "unlock", unlock: { columnId: "c1", itemId: "r1", lockId: "L1" } })).toBe(s);
  });

  it("prune drops expired locks and keeps identity when nothing expired", () => {
    let s = locksReducer({}, { type: "lock", lock: lock(), receivedAt: 0 });
    s = locksReducer(s, { type: "lock", lock: lock({ itemId: "r2", ttlMs: 60000 }), receivedAt: 0 });
    expect(locksReducer(s, { type: "prune", now: 10000 })).toBe(s);
    const out = locksReducer(s, { type: "prune", now: 20000 });
    expect(Object.keys(out)).toEqual(["r2|nya:c1"]);
  });

  it("lockFor is null when there is no lock or its time ran out", () => {
    const s = locksReducer({}, { type: "lock", lock: lock(), receivedAt: 1000 });
    expect(lockFor(s, "r1", "nya:c1", 5000)).toMatchObject({ name: "Maria Lopez" });
    expect(lockFor(s, "r1", "nya:c1", 21000)).toBeNull();
    expect(lockFor(s, "r9", "nya:c1", 5000)).toBeNull();
    expect(lockFor(null, "r1", "nya:c1", 5000)).toBeNull();
  });
});

describe("idlePhase", () => {
  it("active under 10 s, warning to 30 s, expired from 30 s", () => {
    expect(idlePhase(0, 9900)).toBe("active");
    expect(idlePhase(0, 10000)).toBe("warning");
    expect(idlePhase(0, 29900)).toBe("warning");
    expect(idlePhase(0, 30000)).toBe("expired");
  });
  it("the countdown starts at 20 s", () => {
    expect(idleSecondsLeft(0, 10000)).toBe(20);
    expect(idleSecondsLeft(0, 29900)).toBe(1);
    expect(idleSecondsLeft(0, 31000)).toBe(0);
  });
});

describe("lockAnswerKind", () => {
  it("splits the answers", () => {
    expect(lockAnswerKind(200, { lease: "x" })).toBe("held");
    expect(lockAnswerKind(423, { error: "locked" })).toBe("refused");
    expect(lockAnswerKind(503, { error: "live_off" })).toBe("off");
    expect(lockAnswerKind(503, { error: "db_unavailable" })).toBe("unreserved");
    expect(lockAnswerKind(404, { detail: "Not Found" })).toBe("off");
    expect(lockAnswerKind(404, null)).toBe("off");
    expect(lockAnswerKind(404, { error: "not_found" })).toBe("gone");
    expect(lockAnswerKind(409, { error: "not_in_view" })).toBe("gone");
    expect(lockAnswerKind(409, { error: "column_archived" })).toBe("gone");
    expect(lockAnswerKind(403, { error: "column_not_in_view" })).toBe("gone");
    expect(lockAnswerKind(400, { error: "bad_session" })).toBe("bad_session");
    expect(lockAnswerKind(429, { error: "too_many_locks" })).toBe("unreserved");
    expect(lockAnswerKind(0, null)).toBe("unreserved");
    expect(lockAnswerKind(502, null)).toBe("unreserved");
  });
});

describe("words", () => {
  it("name the holder by display name, else A teammate", () => {
    expect(editingLine("Maria Lopez")).toBe("Maria Lopez is editing");
    expect(editingLine("")).toBe("A teammate is editing");
    expect(refusedToast(null)).toBe("A teammate started editing first. Your text is kept: Retry when they finish.");
    expect(takenOverToast("Alex Chen")).toBe("Alex Chen took over this cell. Your text is kept: Review.");
    expect(TAKEN_OVER_BY_YOU).not.toMatch(/lock|session|lease/i);
  });
});
