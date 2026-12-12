// Task 8b: the log export fills the team's columns from the view's NYA columns through the
// server's layout answer (headers, team / overridable, mapping, notInLayout).
import { describe, it, expect, vi } from "vitest";
import * as Excel from "../excel.js";
import {
  INC3_LOG_COLUMNS,
  buildInc3LogRows,
  disagreementMessage,
  exportInc3Log,
  layoutNotes,
  mappedKeys,
} from "../inc3LogExport.js";
import { viewReducer, initialViewState } from "../viewState.js";
import { leaveText } from "../internalEditing.js";

const CRIT = "Critical enough to merit R&R request or Review in Schuff Record shops? (Y/N)";
const HOT = { id: "hot", key: "nya:hot", name: "Hot RFIs", type: "text" };
const CRITC = { id: "crit", key: "nya:crit", name: "Critical enough to merit R&R request or Review in Schuff Record shops?", type: "yesno" };
const NOTES = { id: "notes", key: "nya:notes", name: "Addl Notes", type: "notes" };
const KIND = { id: "kind", key: "nya:kind", name: "INFO/NMA/ACD/RFI", type: "choice", options: [{ id: "o1", label: "NMA" }] };
const ENGR = { id: "engr", key: "nya:engr", name: "Engr", type: "text" };
const COLUMNS = [HOT, CRITC, NOTES, KIND, ENGR];

const LAYOUT = {
  id: "inc3-log",
  name: "INC 3 log",
  headers: INC3_LOG_COLUMNS,
  team: ["Hot RFIs", "Detail Ref", CRIT, "version", "Addl Notes", "Drawing / Spec Impact"],
  overridable: ["Engr", "INFO/NMA/ACD/RFI"],
  mapping: {
    "Hot RFIs": { key: "nya:hot" },
    [CRIT]: { key: "nya:crit" },
    "Addl Notes": { key: "nya:notes" },
    "INFO/NMA/ACD/RFI": { key: "nya:kind" },
    Engr: { key: "nya:engr" },
    version: { ambiguous: ["version", "Version (Y/N)"] },
  },
  notInLayout: ["NYA status"],
};

const log = (over = {}) => ({
  "RFI Number": "316.1",
  Engr: "YH",
  "INFO/NMA/ACD/RFI": "ACD",
  _suggested: ["INFO/NMA/ACD/RFI"],
  ...over,
});
const at = (row, header) => row.values[INC3_LOG_COLUMNS.indexOf(header)];

describe("buildInc3LogRows with a layout", () => {
  it("fills team columns from NYA columns: text as typed, Yes as Y, whole notes, choice by label", () => {
    const [r] = buildInc3LogRows(
      [{ inc3Log: log(), "nya:hot": "Glen", "nya:crit": true, "nya:notes": "n".repeat(3000), "nya:kind": "o1" }],
      { layout: LAYOUT, columns: COLUMNS }
    );
    expect(at(r, "Hot RFIs")).toBe("Glen");
    expect(at(r, CRIT)).toBe("Y");
    expect(at(r, "Addl Notes")).toHaveLength(3000);
    expect(at(r, "INFO/NMA/ACD/RFI")).toBe("NMA");
    expect(r.suggested.has("INFO/NMA/ACD/RFI")).toBe(false);
  });

  it("a blank team value keeps the server's suggestion and its mark", () => {
    const [r] = buildInc3LogRows([{ inc3Log: log() }], { layout: LAYOUT, columns: COLUMNS });
    expect(at(r, "INFO/NMA/ACD/RFI")).toBe("ACD");
    expect(r.suggested.has("INFO/NMA/ACD/RFI")).toBe(true);
    expect(at(r, "Engr")).toBe("YH");
  });

  it("Engr: the team's value wins; differing initials are named, agreeing ones are not", () => {
    const rows = buildInc3LogRows(
      [
        { inc3Log: log(), "nya:engr": "CB" },
        { inc3Log: log({ "RFI Number": "317" }), "nya:engr": "yh" },
      ],
      { layout: LAYOUT, columns: COLUMNS }
    );
    expect(at(rows[0], "Engr")).toBe("CB");
    expect(rows[0].notes.get("Engr")).toBe("Engr: team says CB, the response tag says YH");
    expect(rows[1].notes.size).toBe(0);
    expect(disagreementMessage(rows)).toContain("RFI 316.1");
  });

  it("no layout (older server): team columns stay blank, as before", () => {
    const [r] = buildInc3LogRows([{ inc3Log: log(), "nya:hot": "Glen" }]);
    expect(at(r, "Hot RFIs")).toBeNull();
  });
});

describe("layoutNotes", () => {
  it("an ambiguous team header is blank and named; unmatched ones and extras get header notes", () => {
    const { blank, headerNotes } = layoutNotes(LAYOUT);
    expect(blank.get("version")).toBe("2 NYA columns match: version, Version (Y/N)");
    expect(headerNotes.get("Detail Ref")).toEqual(["No NYA column named Detail Ref in this view."]);
    expect(headerNotes.get("Hot RFIs")).toEqual(["Not in this log: NYA status."]);
    expect(headerNotes.has("Engr")).toBe(false);
  });
});

describe("exportInc3Log with a layout", () => {
  it("asks for the mapped nya keys with whole notes and writes the team's values", async () => {
    const get = vi.fn(async () => ({ items: [{ inc3Log: log(), "nya:hot": "Glen" }] }));
    const save = vi.fn();
    const warn = vi.fn();
    const n = await exportInc3Log({
      api: { get }, meta: { viewId: "v1", view: "INC 3" }, layout: LAYOUT, columns: COLUMNS,
      loadExcel: async () => (Excel), save, warn,
    });
    expect(n).toBe(1);
    const url = get.mock.calls[0][0];
    expect(mappedKeys(LAYOUT).every((k) => url.includes(encodeURIComponent(k)) || url.includes(k))).toBe(true);
    expect(url).toContain("nyaFull=true");
    const wb = new Excel.Workbook();
    await wb.xlsx.load(save.mock.calls[0][0]);
    const ws = wb.getWorksheet("RFIs");
    expect(ws.getRow(2).getCell(1).value).toBe("Glen");
    expect(String(ws.getRow(1).getCell(INC3_LOG_COLUMNS.indexOf("version") + 1).note?.texts?.[0]?.text ?? ws.getRow(1).getCell(INC3_LOG_COLUMNS.indexOf("version") + 1).note)).toContain("Left blank");
    expect(warn.mock.calls[0][0]).toContain("version (2 NYA columns match");
  });
});

describe("internal/full", () => {
  it("puts the whole note in the row and lifts its cut mark", () => {
    const s0 = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "v1" });
    const s1 = viewReducer(s0, {
      type: "load/success", reqId: 1, same: () => false,
      data: { items: [{ id: "c", "nya:notes": "short", _internalTrunc: ["nya:notes"] }], review: [], rejected: [] },
    });
    const s2 = viewReducer(s1, { type: "internal/full", rfiId: "c", key: "nya:notes", value: "long text", version: 4, viewGen: s1.viewGen });
    const row = s2.data.items[0];
    expect(row["nya:notes"]).toBe("long text");
    expect(row._internal["nya:notes"]).toBe(4);
    expect(row._internalTrunc).toEqual([]);
    expect(viewReducer(s1, { type: "internal/full", rfiId: "c", key: "nya:notes", value: "x", viewGen: -1 })).toBe(s1);
  });
});

describe("leaveText", () => {
  it("says what a switch discards", () => {
    expect(leaveText(1, "INC 4")).toBe("A change to NYA columns wasn't saved. Switching to INC 4 discards it.");
    expect(leaveText(2)).toBe("2 changes to NYA columns weren't saved. Switching to another list discards them.");
  });
});

describe("SSK# from the view's Files column (autofill)", () => {
  const SSKC = { id: "ssk", key: "nya:ssk", name: "SSK#", type: "files" };
  const WIN = { ...LAYOUT, columnWins: ["SSK#"], mapping: { ...LAYOUT.mapping, "SSK#": { key: "nya:ssk" } } };
  const files = [
    { src: "acc", ref: "a", name: "SSK-01.pdf" },
    { src: "acc", ref: "b", name: "SSK-02 rev.pdf" },
  ];

  it("writes the column's file names without extension", () => {
    const [r] = buildInc3LogRows([{ inc3Log: log({ "SSK#": "SSK-09" }), "nya:ssk": files }], { layout: WIN, columns: [...COLUMNS, SSKC] });
    expect(at(r, "SSK#")).toBe("SSK-01; SSK-02 rev");
  });

  it("an empty column cell wins over the attachment names", () => {
    const [r] = buildInc3LogRows([{ inc3Log: log({ "SSK#": "SSK-09" }) }], { layout: WIN, columns: [...COLUMNS, SSKC] });
    expect(at(r, "SSK#")).toBeNull();
  });

  it("without the column the server's attachment names stay", () => {
    const [r] = buildInc3LogRows([{ inc3Log: log({ "SSK#": "SSK-09" }) }], { layout: { ...LAYOUT, columnWins: ["SSK#"] }, columns: COLUMNS });
    expect(at(r, "SSK#")).toBe("SSK-09");
  });
});
