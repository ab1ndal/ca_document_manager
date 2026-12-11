// Live presence rules (spec 2026-12-11-live-presence-design.md): the presence map kept from the
// stream, colours, the body a tab sends, the outline CSS and the "Here now" bar.
import { describe, it, expect } from "vitest";
import {
  PRESENCE_PALETTE,
  barPeople,
  cellPresence,
  initialPresence,
  personColor,
  presenceBody,
  presenceCss,
  presenceInitials,
  presenceReducer,
  presenceTip,
} from "../presence.js";

const entry = (extra = {}) => ({
  key: "aaaaaaaaaaaaaaaa",
  person: "0000000a",
  name: "Ana Ruiz",
  item: "r1",
  label: "06090",
  column: "nya:engr",
  where: "table",
  otherTab: false,
  ...extra,
});
const ev = (data) => ({ type: "event", data });

describe("presenceReducer", () => {
  it("adds, updates and removes entries; a leave removes; clear empties", () => {
    let s = presenceReducer(initialPresence, ev({ entries: [entry()] }));
    expect(Object.keys(s)).toEqual(["aaaaaaaaaaaaaaaa"]);
    s = presenceReducer(s, ev({ entries: [entry({ key: "b".repeat(16), person: "0000000b" })] }));
    s = presenceReducer(s, ev({ entries: [entry({ column: "title" })] }));
    // the latest update is last (the bar shows a person's latest position)
    expect(Object.keys(s)).toEqual(["b".repeat(16), "aaaaaaaaaaaaaaaa"]);
    expect(s.aaaaaaaaaaaaaaaa.column).toBe("title");
    s = presenceReducer(s, ev({ entries: [{ key: "aaaaaaaaaaaaaaaa", leave: true }] }));
    expect(Object.keys(s)).toEqual(["b".repeat(16)]);
    expect(presenceReducer(s, { type: "clear" })).toEqual({});
  });

  it("a snapshot replaces everything", () => {
    const s = presenceReducer(initialPresence, ev({ entries: [entry()] }));
    const next = presenceReducer(s, ev({ entries: [entry({ key: "c".repeat(16) })], snapshot: true }));
    expect(Object.keys(next)).toEqual(["c".repeat(16)]);
  });

  it("ignores bad frames and keeps identity when nothing changed", () => {
    const s = presenceReducer(initialPresence, ev({ entries: [entry()] }));
    expect(presenceReducer(s, ev(null))).toBe(s);
    expect(presenceReducer(s, ev({ entries: [{ nope: 1 }] }))).toBe(s);
    expect(presenceReducer(s, { type: "clear" })).not.toBe(s);
    expect(presenceReducer(initialPresence, { type: "clear" })).toBe(initialPresence);
  });
});

describe("personColor", () => {
  it("is stable per person and from the palette", () => {
    expect(personColor("0000000a")).toBe(personColor("0000000a"));
    expect(PRESENCE_PALETTE).toContain(personColor("deadbeef"));
    expect(personColor("00000001")).not.toBe(personColor("00000002"));
    expect(personColor(undefined)).toBe(PRESENCE_PALETTE[0]);
  });
  it("has 8 colours", () => {
    expect(PRESENCE_PALETTE).toHaveLength(8);
  });
});

describe("presenceBody", () => {
  it("keeps a valid position", () => {
    expect(presenceBody({ session: "s", item: "r1~2", label: "4487.1 (reopened)", column: "nya:engr", where: "table" }))
      .toEqual({ session: "s", item: "r1~2", label: "4487.1 (reopened)", column: "nya:engr", where: "table" });
  });
  it("drops keys the server would refuse and cuts the label to 40", () => {
    const b = presenceBody({ session: "s", item: "bad key", label: "x".repeat(50), column: "a/b", where: "panel" });
    expect(b).toEqual({ session: "s", item: null, label: "x".repeat(40), column: null, where: "panel" });
    expect(presenceBody({ session: "s", item: "r".repeat(97), label: "", where: "table" }))
      .toEqual({ session: "s", item: null, label: null, column: null, where: "table" });
    expect(presenceBody({ session: "s", item: "r1", label: "a\nb", where: "table" }).label).toBe("a b");
    // other spaces, format characters -> a space; cut by code points, never half a pair
    expect(presenceBody({ session: "s", item: "r1", label: "a\u00a0b\u200bc", where: "table" }).label).toBe("a b c");
    const emoji = "\u{1F600}".repeat(41);
    expect(presenceBody({ session: "s", item: "r1", label: emoji, where: "table" }).label).toBe("\u{1F600}".repeat(40));
  });
  it("a leave carries only the session", () => {
    expect(presenceBody({ session: "s", leave: true })).toEqual({ session: "s", leave: true });
  });
});

describe("cellPresence / presenceCss", () => {
  const state = (...es) => presenceReducer(initialPresence, ev({ entries: es }));

  it("maps table cells; the panel goes on the number column; other tabs never", () => {
    const s = state(
      entry(),
      entry({ key: "b".repeat(16), person: "0000000b", name: "Bo", item: "r2", column: null, where: "panel" }),
      entry({ key: "c".repeat(16), otherTab: true })
    );
    const m = cellPresence(s, "customIdentifier");
    expect([...m.keys()].sort()).toEqual(["r1|nya:engr", "r2|customIdentifier"]);
    expect(m.get("r1|nya:engr")).toHaveLength(1);
  });

  it("outlines with a name tag; several people stack as +N", () => {
    const one = presenceCss(state(entry()), { numberKey: "customIdentifier" });
    expect(one).toContain('.ag-row[row-id="r1"] .ag-cell[col-id="nya\\3a engr"]');
    expect(one).toMatch(/outline: 2px solid/);
    expect(one).toContain('content: "Ana"');
    const two = presenceCss(
      state(entry(), entry({ key: "b".repeat(16), person: "0000000b", name: "Bo Li" }), entry({ key: "d".repeat(16), person: "0000000d", name: "Cy" })),
      { numberKey: "customIdentifier" }
    );
    expect(two).toContain('content: "Cy +2"');
  });

  it("escapes names so CSS can't break or be injected", () => {
    const css = presenceCss(state(entry({ name: 'Ev"il\\} body{x:1}\n' })), { numberKey: "n" });
    expect(css).not.toContain("body{");
    expect(css).toContain('content: "Ev\\22 il\\5c \\7d "');
  });

  it("no name tag on a cell someone else holds a lock on (the outline stays)", () => {
    const locks = { "r1|nya:engr": { name: "Ana Ruiz", you: false, expiresAt: 2000 } };
    const css = presenceCss(state(entry()), { numberKey: "n", locks, now: 1000 });
    expect(css).toMatch(/outline: 2px solid/);
    expect(css).not.toContain("content:");
    // a lock whose lease ran out (its unlock missed) no longer hides the tag
    expect(presenceCss(state(entry()), { numberKey: "n", locks, now: 3000 })).toContain("content:");
  });

  it("scoped to the table's root", () => {
    expect(presenceCss(state(entry()), { numberKey: "n", scope: "[data-presence-grid]" }))
      .toMatch(/^\[data-presence-grid\] \.ag-row/);
  });

  it("nothing for an empty map", () => {
    expect(presenceCss(initialPresence, { numberKey: "n" })).toBe("");
  });
});

describe("barPeople", () => {
  it("one chip per person, latest position; own other tabs as you", () => {
    const s = presenceReducer(
      initialPresence,
      ev({
        entries: [
          entry(),
          entry({ key: "b".repeat(16), item: "r9" }),
          entry({ key: "c".repeat(16), person: "0000000c", name: "Me", otherTab: true }),
        ],
      })
    );
    const bar = barPeople(s);
    expect(bar.map((p) => [p.person, p.entry.item, p.you])).toEqual([
      ["0000000a", "r9", false],
      ["0000000c", "r1", true],
    ]);
  });
});

describe("words", () => {
  it("initials", () => {
    expect(presenceInitials("Ana Ruiz")).toBe("AR");
    expect(presenceInitials("Cher")).toBe("C");
    expect(presenceInitials("  ana maria ruiz ")).toBe("AR");
    expect(presenceInitials("")).toBe("?");
  });
  it("tips", () => {
    expect(presenceTip({ name: "Ana Ruiz", label: "06090", noun: "RFI", columnName: "Engr", where: "table", inList: true }))
      .toBe("Ana Ruiz · RFI 06090 · Engr");
    expect(presenceTip({ name: "Ana Ruiz", label: "06090", noun: "RFI", where: "panel", inList: true }))
      .toBe("Ana Ruiz · on RFI 06090");
    expect(presenceTip({ name: "Ana Ruiz", label: "06090", noun: "RFI", columnName: "Engr", where: "table", inList: false }))
      .toBe("Ana Ruiz · RFI 06090 · not in this list");
    expect(presenceTip({ name: "", label: null, where: "table", inList: false })).toBe("A teammate · in this view");
    expect(presenceTip({ name: "Me", you: true, label: "06090", noun: "RFI", where: "table", inList: true }))
      .toBe("You (other tab) · RFI 06090");
  });
});
