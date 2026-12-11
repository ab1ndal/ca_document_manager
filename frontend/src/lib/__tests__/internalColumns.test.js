import { describe, it, expect } from "vitest";
import layoutCases from "../../../../tests/data/log_layout_cases.json";
import {
  NYA_PREFIX, LIMITS, parseKey, columnsForView, internalField, displayInternal, validateInternal,
  sameInternalValue, internalFilterText, internalComparator, mergeTeamValue, formatInternalForExport,
  TYPE_WORDS, NOT_LOADED, displayInternalInitials,
} from "../internalColumns.js";

const status = {
  id: "status", key: "nya:status", name: "NYA status", type: "choice", scope: "view", viewId: "v3",
  options: [
    { id: "o1", label: "Drafting", retired: false },
    { id: "o10", label: "In review", retired: false },
    { id: "o2", label: "Uploaded", retired: false },
    { id: "o3", label: "Old step", retired: true },
  ],
};
const col = (type, extra = {}) => ({ id: type, key: `nya:${type}`, name: type, type, scope: "project", viewId: null, options: [], ...extra });

describe("keys and scope", () => {
  it("parses nya keys only", () => {
    expect(NYA_PREFIX).toBe("nya:");
    expect(parseKey("nya:hot")).toBe("hot");
    expect(parseKey("nya:")).toBeNull();
    expect(parseKey("nya:Bad Id")).toBeNull();
    expect(parseKey("status")).toBeNull();
    expect(parseKey(null)).toBeNull();
  });

  it("columnsForView keeps project scope + own view scope only", () => {
    const all = [
      col("text", { id: "engr", key: "nya:engr" }),
      { ...status },
      { ...status, id: "other", key: "nya:other", viewId: "v2" },
      col("notes", { id: "gone", key: "nya:gone", archivedAt: "2026-12-01T00:00:00Z" }),
    ];
    expect(columnsForView(all, "v3").map((c) => c.id)).toEqual(["engr", "status"]);
    expect(columnsForView(all, "v2").map((c) => c.id)).toEqual(["engr", "other"]);
    expect(columnsForView(null, "v3")).toEqual([]);
  });

  it("internalField is a picker / table field under category nya", () => {
    expect(internalField(status)).toEqual({ key: "nya:status", label: "NYA status", type: "nya-choice", category: "nya", internal: status });
  });

  it("type words never show the raw type", () => {
    expect(TYPE_WORDS).toEqual({ text: "Text", notes: "Notes", date: "Date", choice: "Choice", yesno: "Yes/No", number: "Number", person: "Person", files: "Files" });
    expect(LIMITS).toEqual({ text: 500, notes: 10000, name: 80, option: 80, options: 100 });
  });
});

describe("displayInternal", () => {
  it("Files: the file names joined", () => {
    const files = { type: "files" };
    expect(displayInternal(files, [{ src: "acc", ref: "a", name: "SSK-01.pdf" }, { src: "acc", ref: "b", name: "x.pdf" }])).toBe("SSK-01.pdf; x.pdf");
    expect(displayInternal(files, [])).toBeNull();
  });

  it("retired and unknown option never shows an id", () => {
    expect(displayInternal(status, "o10")).toBe("In review");
    expect(displayInternal(status, "o3")).toBe("Old step (retired)");
    expect(displayInternal(status, "o99")).toBe("Unknown option");
    expect(displayInternal({ type: "choice" }, "o1")).toBe(NOT_LOADED);
    expect(NOT_LOADED).toBe("Not loaded");
  });
  it("date shows MM/DD/YYYY", () => {
    expect(displayInternal(col("date"), "2026-03-14")).toBe("03/14/2026");
  });
  it("yes/no, number, text, blank", () => {
    expect(displayInternal(col("yesno"), true)).toBe("Yes");
    expect(displayInternal(col("yesno"), false)).toBe("No");
    expect(displayInternal(col("number"), 2.5)).toBe("2.5");
    expect(displayInternal(col("number"), 10)).toBe("10");
    expect(displayInternal(col("text"), "Glen")).toBe("Glen");
    expect(displayInternal(col("text"), null)).toBeNull();
    expect(displayInternal(col("text"), undefined)).toBeNull();
  });
});

describe("validateInternal mirrors server limits", () => {
  const ok = (c, raw, value) => expect(validateInternal(c, raw)).toEqual({ ok: true, value });
  const bad = (c, raw, code) => {
    const r = validateInternal(c, raw);
    expect(r.ok).toBe(false);
    expect(r.code).toBe(code);
    expect(typeof r.message).toBe("string");
    expect(r.message).not.toMatch(/o\d+/);
  };
  it("text folds newlines and tabs, trims, clears on blank, 500 chars", () => {
    ok(col("text"), " a\r\nb\tc ", "a b c");
    ok(col("text"), "   ", null);
    ok(col("text"), null, null);
    ok(col("text"), "x".repeat(500), "x".repeat(500));
    bad(col("text"), "x".repeat(501), "too_long");
    bad(col("text"), 5, "bad_text");
  });
  it("notes keep newlines, trim the end, 10,000 chars", () => {
    ok(col("notes"), "a\nb  \n", "a\nb");
    ok(col("notes"), " \n ", null);
    bad(col("notes"), "x".repeat(10001), "too_long");
  });
  it("dates are real calendar days in 1900-2199", () => {
    ok(col("date"), "2024-02-29", "2024-02-29");
    bad(col("date"), "2023-02-29", "bad_date");
    bad(col("date"), "1899-12-31", "bad_date");
    bad(col("date"), "2200-01-01", "bad_date");
    bad(col("date"), "03/14/2026", "bad_date");
    ok(col("date"), "", null);
  });
  it("numbers: finite, |x| <= 1e15, numeric text from an input, no booleans", () => {
    ok(col("number"), 3, 3);
    ok(col("number"), "2.50", 2.5);
    ok(col("number"), "", null);
    bad(col("number"), true, "bad_number");
    bad(col("number"), "abc", "bad_number");
    bad(col("number"), 1e16, "bad_number");
    bad(col("number"), Infinity, "bad_number");
  });
  it("yes/no takes booleans only", () => {
    ok(col("yesno"), true, true);
    ok(col("yesno"), false, false);
    bad(col("yesno"), "yes", "bad_yesno");
  });
  it("choice: a live option of that column", () => {
    ok(status, "o2", "o2");
    bad(status, "o3", "retired_option");
    bad(status, "o99", "unknown_option");
    ok(status, null, null);
  });
});

describe("sameInternalValue", () => {
  it("a boolean is never equal to a number", () => {
    expect(sameInternalValue(true, 1)).toBe(false);
    expect(sameInternalValue(2, 2.0)).toBe(true);
    expect(sameInternalValue("a", "a")).toBe(true);
    expect(sameInternalValue(null, undefined)).toBe(true);
    expect(sameInternalValue("1", 1)).toBe(false);
  });
});

describe("filter and sort work on what the cell shows", () => {
  it("internalFilterText gives the shown label", () => {
    expect(internalFilterText(status, "o10")).toBe("In review");
    expect(internalFilterText(col("yesno"), true)).toBe("Yes");
    expect(internalFilterText(col("date"), "2026-03-14")).toBe("03/14/2026");
    expect(internalFilterText(col("text"), null)).toBe("");
  });

  const sortWith = (c, values, desc = false) => {
    const cmp = internalComparator(c);
    const out = [...values].sort((a, b) => cmp(a, b, null, null, desc));
    return desc ? out.reverse() : out;
  };

  it("internalComparator sorts choice in option order not by id", () => {
    expect(sortWith(status, ["o2", null, "o3", "o10", "o1", "o99"])).toEqual(["o1", "o10", "o2", "o3", "o99", null]);
  });
  it("blanks last both ways", () => {
    expect(sortWith(status, ["o2", null, "o1"], true)).toEqual(["o2", "o1", null]);
    expect(sortWith(col("text"), [null, "b", "A"], true)).toEqual(["b", "A", null]);
  });
  it("numbers sort numerically", () => {
    expect(sortWith(col("number"), [10, 2, null, -1])).toEqual([-1, 2, 10, null]);
  });
  it("yes before no, dates by ISO, text casefolded", () => {
    expect(sortWith(col("yesno"), [false, true])).toEqual([true, false]);
    expect(sortWith(col("date"), ["2026-03-01", "2025-12-31"])).toEqual(["2025-12-31", "2026-03-01"]);
    expect(sortWith(col("text"), ["b", "A", "a"])).toEqual(["A", "a", "b"]);
  });
});

describe("mergeTeamValue parity with the server (tests/data/log_layout_cases.json)", () => {
  // The layout as GET /views/{v}/log-layouts answers it: header lists, no types.
  const layout = {
    id: "inc3-log",
    team: ["Hot RFIs", "Addl Notes", "Detail Ref"],
    overridable: ["INFO/NMA/ACD/RFI", "Engr"],
  };
  for (const c of layoutCases.cases) {
    it(c.name, () => {
      expect(mergeTeamValue(c.header, layout, c.team, c.server)).toEqual(c.expect);
    });
  }
});

describe("formatInternalForExport", () => {
  it("export formats choice label, yes/no, date, number, notes", () => {
    expect(formatInternalForExport(status, "o3")).toBe("Old step (retired)");
    expect(formatInternalForExport(col("yesno"), false)).toBe("No");
    expect(formatInternalForExport(col("number"), 2.5)).toBe("2.5");
    expect(formatInternalForExport(col("notes"), "a\nb")).toBe("a\nb");
    expect(formatInternalForExport(col("text"), null)).toBe("-");
  });
  it("NYA dates are real Excel dates (UTC midnight)", () => {
    const d = formatInternalForExport(col("date"), "2026-03-14");
    expect(d).toBeInstanceOf(Date);
    expect(d.toISOString()).toBe("2026-03-14T00:00:00.000Z");
  });
});

describe("Person columns (people-directory Task 7)", () => {
  const team = col("person", { id: "engr", key: "nya:engr" });
  const ES = "aaaaaaaaaaa1";
  const AZ = "aaaaaaaaaaa2";
  const HDR = "aaaaaaaaaaa3";
  const people = {
    [ES]: { label: "Eleanor Siow (ES)", initials: "ES", status: "active" },
    [AZ]: { label: "Ana Zhou (AZ)", initials: "AZ", status: "inactive" },
    [HDR]: { label: "HDR", initials: "HDR", status: "former" },
  };

  it("person list displays all labels with the status marker", () => {
    expect(displayInternal(team, [ES, AZ], people)).toBe("Eleanor Siow (ES); Ana Zhou (AZ) (inactive)");
    expect(displayInternal(team, [HDR], people)).toBe("HDR (left NYA)");
    expect(displayInternal(team, ES, people)).toBe("Eleanor Siow (ES)"); // a bare string = one person
    expect(displayInternal(team, [], people)).toBeNull();
  });

  it("unknown person shows Unknown person never id", () => {
    expect(displayInternal(team, [ES, "ffffffffffff"], people)).toBe("Eleanor Siow (ES); Unknown person");
    expect(displayInternal(team, [ES])).toBe("Unknown person");
    expect(formatInternalForExport(team, ["ffffffffffff"], people)).toBe("Unknown person");
  });

  it("person list filters by any member: label or initials", () => {
    const text = internalFilterText(team, [ES, AZ, HDR], people);
    for (const needle of ["Eleanor", "AZ", "Ana Zhou", "HDR"]) expect(text).toContain(needle);
    expect(text).not.toContain(ES);
    expect(internalFilterText(team, null, people)).toBe("");
  });

  it("displayInternalInitials gives AG, AZ", () => {
    const map = { ...people, [ES]: { label: "Ana Garcia (AG)", initials: "AG", status: "active" } };
    expect(displayInternalInitials(team, [ES, AZ], map)).toBe("AG, AZ");
    expect(displayInternalInitials(team, [ES, AZ, HDR], map)).toBe("AG, AZ, HDR");
    expect(displayInternalInitials(team, ["ffffffffffff"], map)).toBe("Unknown person");
    expect(displayInternalInitials(team, null, map)).toBeNull();
  });

  it("export person cell is Name (INI) without marker", () => {
    expect(formatInternalForExport(team, [ES, AZ, HDR], people)).toBe("Eleanor Siow (ES); Ana Zhou (AZ); HDR");
    expect(formatInternalForExport(team, null, people)).toBe("-");
  });

  it("no directory id appears in export cells or rendered text", () => {
    const values = [[ES], [AZ, HDR], ["ffffffffffff", ES]];
    for (const v of values) {
      for (const text of [
        displayInternal(team, v, people),
        internalFilterText(team, v, people),
        displayInternalInitials(team, v, people),
        formatInternalForExport(team, v, people),
        displayInternal(team, v),
      ]) {
        for (const id of [ES, AZ, HDR, "ffffffffffff"]) expect(String(text)).not.toContain(id);
      }
    }
  });

  it("person column sorts by the lead's label, then team size; blanks last", () => {
    const cmp = internalComparator(team, () => people);
    const rows = [[AZ], null, [ES, AZ], [ES]];
    const sorted = [...rows].sort((a, b) => cmp(a, b, null, null, false));
    expect(sorted).toEqual([[AZ], [ES], [ES, AZ], null]);
    const desc = [...rows].sort((a, b) => -cmp(a, b, null, null, true));
    expect(desc[desc.length - 1]).toBeNull();
  });

  it("the comparator reads the map at sort time (a rename re-sorts without a new column)", () => {
    let map = people;
    const cmp = internalComparator(team, () => map);
    expect(cmp([ES], [AZ], null, null, false)).toBeGreaterThan(0); // Ana < Eleanor
    map = { ...people, [ES]: { label: "Aaron Siow (AS)", initials: "AS", status: "active" } };
    expect(cmp([ES], [AZ], null, null, false)).toBeLessThan(0);
  });

  it("validates a team: ordered distinct ids, 1..8, a bare string read as [id]", () => {
    expect(validateInternal(team, [ES, AZ])).toEqual({ ok: true, value: [ES, AZ] });
    expect(validateInternal(team, ES)).toEqual({ ok: true, value: [ES] });
    expect(validateInternal(team, [])).toEqual({ ok: true, value: null });
    expect(validateInternal(team, null)).toEqual({ ok: true, value: null });
    expect(validateInternal(team, [ES, ES]).code).toBe("duplicate_person");
    expect(validateInternal(team, ["Ana"]).code).toBe("unknown_person");
    expect(validateInternal(team, { id: ES }).code).toBe("bad_person");
    const nine = Array.from({ length: 9 }, (_, i) => "aaaaaaaaaab" + i);
    expect(validateInternal(team, nine).code).toBe("too_many_people");
    expect(validateInternal(team, nine.slice(0, 8)).ok).toBe(true);
  });

  it("a team equals the same ids in the same order", () => {
    expect(sameInternalValue([ES, AZ], [ES, AZ])).toBe(true);
    expect(sameInternalValue([ES, AZ], [AZ, ES])).toBe(false);
    expect(sameInternalValue([ES], ES)).toBe(false);
    expect(sameInternalValue([ES], null)).toBe(false);
  });

  it("displayInternal reads the value it is given and keeps the two-argument form for non-person columns", () => {
    expect(displayInternal(status, "o10")).toBe(displayInternal(status, "o10", people));
    expect(displayInternal(col("date"), "2026-03-02")).toBe("03/02/2026");
    expect(displayInternal(col("yesno"), true, people)).toBe("Yes");
    expect(internalFilterText(col("text"), "x", people)).toBe("x");
    expect(formatInternalForExport(col("number"), 3, people)).toBe("3");
  });
});
