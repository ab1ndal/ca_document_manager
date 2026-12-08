// INC 3 log "Engr" from a Person column (people-directory Task 9): the team's initials, 8b's
// disagreement rule, and the old texts of a Text -> Person convert until a team is assigned.
import { describe, it, expect, vi } from "vitest";
import { INC3_LOG_COLUMNS, buildInc3LogRows, disagreementMessage, exportInc3Log, oldTextMessage } from "../inc3LogExport.js";

const log = (over = {}) => ({
  "RFI Number": "316.1",
  Description: "INC 3 - Seq 15 - Beam",
  Response: "[JB] ACD required.",
  Engr: "JB",
  ...over,
});

const ID = {
  ag: "a00000000001", az: "a00000000002", jb: "a00000000003", cb: "a00000000004",
  yh: "a00000000005", hdr: "a00000000006", sch: "a00000000007",
};
const PEOPLE = {
  [ID.ag]: { label: "Ana Garcia (AG)", initials: "AG", status: "active" },
  [ID.az]: { label: "Ana Zhou (AZ)", initials: "AZ", status: "active" },
  [ID.jb]: { label: "Jay Bell (JB)", initials: "JB", status: "inactive" },
  [ID.cb]: { label: "Carl Bo (CB)", initials: "CB", status: "active" },
  [ID.yh]: { label: "Yu Han (YH)", initials: "YH", status: "active" },
  [ID.hdr]: { label: "HDR", initials: "HDR", status: "active" },
  [ID.sch]: { label: "SCHUFF", initials: "SCHUFF", status: "active" },
};
const PERSON_ENGR = { id: "pe", key: "nya:pe", name: "Engr", type: "person", scope: "project" };
const CONVERTED_ENGR = {
  ...PERSON_ENGR,
  convertedFrom: [{ columnId: "t2", viewName: "INC 2" }, { columnId: "t3", viewName: "INC 3" }],
};
const ENGR_LAYOUT = {
  id: "inc3-log", name: "INC 3 log", headers: INC3_LOG_COLUMNS,
  team: [], overridable: ["Engr"], mapping: { Engr: { key: "nya:pe" } }, notInLayout: [],
};
const engrAt = (row) => row.values[INC3_LOG_COLUMNS.indexOf("Engr")];
const engrRow = (id, value, tag = "JB", number = "316.1") => ({ id, "nya:pe": value, inc3Log: log({ "RFI Number": number, Engr: tag }) });
const build = (rows, extra = {}) => buildInc3LogRows(rows, { layout: ENGR_LAYOUT, columns: [PERSON_ENGR], people: PEOPLE, ...extra });

describe("INC 3 log Engr from a Person column", () => {
  it("engr person value only", () => {
    const [row] = build([engrRow("r1", [ID.ag, ID.az], "")]);
    expect(engrAt(row)).toBe("AG, AZ");
    expect(row.notes.size).toBe(0);
  });

  it("engr response tag only", () => {
    const [row] = build([engrRow("r1", null, "JB")]);
    expect(engrAt(row)).toBe("JB");
    expect(row.notes.size).toBe(0);
  });

  it("engr both agree", () => {
    // a different lead with the same members agrees (8b's set comparison); lead first
    const [row] = build([engrRow("r1", [ID.az, ID.ag], "AG, AZ")]);
    expect(engrAt(row)).toBe("AZ, AG");
    expect(row.notes.size).toBe(0);
    expect(disagreementMessage([row])).toBe("");
  });

  it("engr both differ", () => {
    const rows = build([engrRow("r1", [ID.ag, ID.az], "JB", "316.1")]);
    expect(engrAt(rows[0])).toBe("AG, AZ");
    expect(rows[0].notes.get("Engr")).toBe("Engr: team says AG, AZ, the response tag says JB");
    expect(disagreementMessage(rows)).toContain("RFI 316.1");
  });

  it("engr inactive person keeps initials", () => {
    const [row] = build([engrRow("r1", [ID.jb], "JB")]);
    expect(engrAt(row)).toBe("JB");
    expect(row.notes.size).toBe(0);
  });

  it("engr company label kept whole", () => {
    // "CB, YH, HDR, SCHUFF" converted (5b), then exported: unchanged, never an "S"
    const [row] = build([engrRow("r1", [ID.cb, ID.yh, ID.hdr, ID.sch], "")]);
    expect(engrAt(row)).toBe("CB, YH, HDR, SCHUFF");
    const [tagged] = build([engrRow("r1", [ID.cb, ID.yh, ID.hdr, ID.sch], "CB")]);
    expect(engrAt(tagged)).toBe("CB, YH, HDR, SCHUFF");
    expect(tagged.notes.get("Engr")).toBe("Engr: team says CB, YH, HDR, SCHUFF, the response tag says CB");
  });

  it("engr text column still mapped as in phase 1", () => {
    const TEXT = { id: "te", key: "nya:pe", name: "Engr", type: "text" };
    const [row] = buildInc3LogRows([engrRow("r1", "AG", "JB")], { layout: ENGR_LAYOUT, columns: [TEXT], people: PEOPLE });
    expect(engrAt(row)).toBe("AG");
    expect(row.notes.get("Engr")).toBe("Engr: team says AG, the response tag says JB");
  });

  it("engr no person column", () => {
    const layout = { ...ENGR_LAYOUT, mapping: {} };
    const [row] = buildInc3LogRows([engrRow("r1", [ID.ag], "JB")], { layout, columns: [], people: PEOPLE });
    expect(engrAt(row)).toBe("JB");
    expect(row.notes.size).toBe(0);
  });

  it("no id ever reaches a cell", () => {
    const [row] = build([engrRow("r1", [ID.ag, "ffffffffffff"], "")]);
    expect(engrAt(row)).toBe("AG, Unknown person");
    expect(JSON.stringify(row.values)).not.toContain("ffffffffffff");
  });
});

describe("INC 3 log Engr after a Text -> Person convert", () => {
  const OLD = {
    r1: [{ viewName: "INC 2", text: "JB w/ XQ", thisView: false }],
    r2: [{ viewName: "INC 3", text: "JB", thisView: true }, { viewName: "INC 2", text: "ES", thisView: false }],
    r3: [{ viewName: "INC 2", text: "ES", thisView: false }, { viewName: "INC 3", text: "JB", thisView: false }],
  };
  const conv = (rows) => build(rows, { columns: [CONVERTED_ENGR], oldTexts: OLD });

  it("engr unmatched after convert keeps old text with note", () => {
    const rows = conv([engrRow("r1", null, "", "05891")]);
    expect(engrAt(rows[0])).toBe("JB w/ XQ");
    expect(rows[0].notes.get("Engr")).toBe('Engr: not yet assigned in the app; old text "JB w/ XQ"');
    expect(oldTextMessage(rows)).toContain("Engr not assigned since the convert (old text shown): RFI 05891");
    expect(disagreementMessage(rows)).toBe("");
  });

  it("engr conflicting after convert shows each view's text", () => {
    const [inside, outside] = conv([engrRow("r2", null, "", "1"), engrRow("r3", null, "", "2")]);
    expect(engrAt(inside)).toBe("JB");
    expect(engrAt(outside)).toBe("INC 2: ES; INC 3: JB");
  });

  it("an old text that differs from the response tag also says so", () => {
    const [row] = conv([engrRow("r1", null, "AG", "05891")]);
    expect(row.notes.get("Engr")).toBe(
      'Engr: not yet assigned in the app; old text "JB w/ XQ"\nEngr: team says JB w/ XQ, the response tag says AG'
    );
  });

  it("engr assigned after convert drops the old text", () => {
    const [row] = conv([engrRow("r1", [ID.ag], "AG")]);
    expect(engrAt(row)).toBe("AG");
    expect(row.notes.size).toBe(0);
    expect(row.oldText).toBe(false);
  });

  const loadExcel = () => import("../excel.js");
  const apiWith = (fails) => ({
    get: vi.fn(async (url) => {
      if (url.includes("/converted-texts")) {
        if (fails) throw new Error("network");
        return { texts: { r1: OLD.r1 } };
      }
      return {
        items: [engrRow("r1", null, "AG", "05891"), engrRow("r9", [ID.az], "AZ", "05900")],
        internalPeople: { [ID.az]: PEOPLE[ID.az] },
      };
    }),
  });
  const meta = { view: "INC 3", viewId: "inc-3" };

  it("one old-texts read per export; the warning names the RFI", async () => {
    const api = apiWith(false);
    const warn = vi.fn();
    const n = await exportInc3Log({ api, data: {}, meta, layout: ENGR_LAYOUT, columns: [CONVERTED_ENGR], loadExcel, save: vi.fn(), warn });
    expect(n).toBe(2);
    const reads = api.get.mock.calls.map((c) => c[0]).filter((u) => u.includes("converted-texts"));
    expect(reads).toEqual(["/internal-columns/pe/converted-texts?view=inc-3"]);
    expect(warn.mock.calls.map((c) => c[0]).join("\n")).toContain("Engr not assigned since the convert (old text shown): RFI 05891");
  });

  it("engr old texts request fails is loud", async () => {
    const api = apiWith(true);
    const warn = vi.fn();
    const save = vi.fn();
    await exportInc3Log({ api, data: {}, meta, layout: ENGR_LAYOUT, columns: [CONVERTED_ENGR], loadExcel, save, warn });
    expect(save).toHaveBeenCalledTimes(1);
    expect(warn).toHaveBeenCalledWith("Old Engr texts could not be read; Engr shows the response tag for unassigned RFIs.");
  });

  it("a Person column made without a convert reads no old texts", async () => {
    const api = apiWith(false);
    await exportInc3Log({ api, data: {}, meta, layout: ENGR_LAYOUT, columns: [PERSON_ENGR], loadExcel, save: vi.fn(), warn: vi.fn() });
    expect(api.get.mock.calls.some((c) => c[0].includes("converted-texts"))).toBe(false);
  });
});
