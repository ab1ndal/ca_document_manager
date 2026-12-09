import { describe, it, expect } from "vitest";
import { caveat, dueColumnName, onTimeLine } from "../dashboard.js";
import { isRetiredLabel, resolveColumns } from "../fieldCatalog.js";
import { tallyInfo } from "../personTally.js";

const ON_TIME = { rate: 0.8, onTime: 8, late: 2, noDueDate: 0 };

describe("two due dates: words name the date actually used", () => {
  it("dashboard: on-time line, column name and caveat follow overdueBy", () => {
    expect(onTimeLine(ON_TIME, "review_time")).toBe("8 of 10 answered by the NYA due (calculated) date");
    expect(onTimeLine(ON_TIME, "acc")).toBe("8 of 10 answered by the Due (ACC) date");
    expect(onTimeLine(ON_TIME)).toBe("8 of 10 answered by the Due (ACC) date"); // an older server
    expect(dueColumnName("review_time")).toBe("NYA due (calculated)");
    expect(caveat("review_time")).toContain("NYA due (calculated)");
    expect(caveat("acc")).toContain("ACC's current due date");
  });

  it("tally (i) text follows overdueBy", () => {
    expect(tallyInfo("review_time")).toContain("past NYA due (calculated)");
    expect(tallyInfo("acc")).toContain("past Due (ACC)");
  });
});

describe("retired default column names", () => {
  const catalog = (itemKind, fields) => ({ itemKind, fields });
  const builtin = (key, name, type = "date") => ({ key, name, label: name, origin: "builtin", type });

  it("an old default name shows the catalog's current name; a typed label stays", () => {
    const rfi = catalog("rfi", [builtin("dueDate", "Due (ACC)"), builtin("nyaReviewDue", "NYA due (calculated)")]);
    const out = resolveColumns(
      [
        { key: "dueDate", label: "Due (per ACC)", enabled: true },
        { key: "nyaReviewDue", label: "Our due", enabled: true },
      ],
      rfi
    );
    expect(out.map((c) => c.label)).toEqual(["Due (ACC)", "Our due"]);
  });

  it("per kind: 'Due date' is retired on submittals only", () => {
    expect(isRetiredLabel("submittal", "dueDate", "Due date")).toBe(true);
    expect(isRetiredLabel("rfi", "dueDate", "Due date")).toBe(false);
    expect(isRetiredLabel("submittal", "nyaReviewDue", " NYA review due (business days) ")).toBe(true);
    expect(isRetiredLabel("rfi", "nyaReviewDue", "NYA review due")).toBe(true);
  });
});
