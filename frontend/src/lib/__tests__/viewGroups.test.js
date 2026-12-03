import { describe, it, expect } from "vitest";
import {
  GROUPS,
  DEFAULT_GROUP,
  isGroup,
  groupFromUrl,
  searchWithGroup,
  groupCountText,
  coverageText,
  inaccessibleText,
  goneText,
  detailWaitingText,
  ungroupedText,
  exportGroupLabel,
  exportGroupSlug,
} from "../viewGroups.js";

describe("GROUPS", () => {
  it("lists the four groups in order, default first", () => {
    expect(GROUPS).toEqual([
      { key: "with_nya", label: "With NYA now" },
      { key: "open_other", label: "Open, with others" },
      { key: "closed", label: "Closed" },
      { key: "all", label: "All" },
    ]);
    expect(DEFAULT_GROUP).toBe("with_nya");
    expect(isGroup("closed")).toBe(true);
    expect(isGroup("nope")).toBe(false);
    expect(isGroup(undefined)).toBe(false);
  });
});

describe("groupFromUrl", () => {
  it("reads ?show=, unknown or absent -> default", () => {
    expect(groupFromUrl("?show=closed")).toBe("closed");
    expect(groupFromUrl("?view=inc-1&show=all")).toBe("all");
    expect(groupFromUrl("?show=bogus")).toBe("with_nya");
    expect(groupFromUrl("")).toBe("with_nya");
    expect(groupFromUrl(undefined)).toBe("with_nya");
    expect(groupFromUrl("?show=")).toBe("with_nya");
  });
});

describe("searchWithGroup", () => {
  it("sets show, keeps other params; default or unknown removes it", () => {
    expect(searchWithGroup("?view=inc-1", "closed")).toBe("?view=inc-1&show=closed");
    expect(searchWithGroup("?view=inc-1&show=closed", "all")).toBe("?view=inc-1&show=all");
    expect(searchWithGroup("?view=inc-1&show=closed", "with_nya")).toBe("?view=inc-1");
    expect(searchWithGroup("?show=closed", "with_nya")).toBe("");
    expect(searchWithGroup("", "bogus")).toBe("");
    expect(searchWithGroup(undefined, "open_other")).toBe("?show=open_other");
  });
});

describe("words", () => {
  it("groupCountText pluralises and groups thousands", () => {
    expect(groupCountText(1204)).toBe("1,204 RFIs NYA took part in");
    expect(groupCountText(1)).toBe("1 RFI NYA took part in");
    expect(groupCountText(0)).toBe("0 RFIs NYA took part in");
    expect(groupCountText(undefined)).toBe("0 RFIs NYA took part in");
  });
  it("coverageText", () => {
    expect(coverageText(12)).toBe("12 RFIs not checked yet — closed RFIs NYA took part in may be missing");
    expect(coverageText(1)).toBe("1 RFI not checked yet — closed RFIs NYA took part in may be missing");
  });
  it("inaccessibleText", () => {
    expect(inaccessibleText(4)).toBe("4 RFIs NYA's ACC account can't see");
    expect(inaccessibleText(1)).toBe("1 RFI NYA's ACC account can't see");
  });
  it("goneText", () => {
    expect(goneText(3)).toBe("3 RFIs NYA took part in are no longer in ACC");
    expect(goneText(1)).toBe("1 RFI NYA took part in is no longer in ACC");
  });
  it("detailWaitingText", () => {
    expect(detailWaitingText(2500)).toBe("2,500 closed RFIs waiting for a refresh — the next syncs re-read them.");
    expect(detailWaitingText(1)).toBe("1 closed RFI waiting for a refresh — the next syncs re-read them.");
  });
  it("ungroupedText", () => {
    expect(ungroupedText(2)).toBe("2 RFIs not sorted into a group yet — missing from every group until the next full sync");
    expect(ungroupedText(1)).toMatch(/^1 RFI not sorted/);
  });
});

describe("export names", () => {
  it("label and file-name slug per group; unknown -> default", () => {
    expect(GROUPS.map((g) => exportGroupSlug(g.key))).toEqual(["With_NYA_now", "Open_with_others", "Closed", "All"]);
    expect(exportGroupLabel("open_other")).toBe("Open, with others");
    expect(exportGroupLabel("bogus")).toBe("With NYA now");
    expect(exportGroupSlug(undefined)).toBe("With_NYA_now");
  });
});
