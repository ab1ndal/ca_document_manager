// Person labels of a view (people-directory Task 7): every answer's `internalPeople` merges into
// one per-view map beside the rows, so the rows, decision, PUT 200, 409 and detail answers all
// resolve; a later entry for an id replaces the earlier one.
import { describe, it, expect } from "vitest";
import { viewReducer, initialViewState } from "../viewState.js";
import { displayInternal } from "../internalColumns.js";
import { formatCell } from "../cellFormat.js";

const ES = "aaaaaaaaaaa1";
const AZ = "aaaaaaaaaaa2";
const TEAM = { id: "engr", key: "nya:engr", name: "Engr", type: "person" };
const row = (id, extra = {}) => ({ id, decision: null, newState: null, ...extra });
const entry = (label, initials, status = "active") => ({ label, initials, status });

function loaded() {
  const s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "v" });
  return viewReducer(s, {
    type: "load/success",
    reqId: 1,
    data: {
      items: [row("a", { "nya:engr": [ES], _internal: { "nya:engr": 1 } }), row("b")],
      review: [],
      rejected: [],
      internalPeople: { [ES]: entry("Eleanor Siow (ES)", "ES") },
    },
  });
}
const shown = (s, id = "a") => displayInternal(TEAM, s.data.items.find((r) => r.id === id)?.["nya:engr"], s.data.internalPeople);

describe("person label resolves after a PUT, a 409 and a decision response", () => {
  it("rows answer", () => expect(shown(loaded())).toBe("Eleanor Siow (ES)"));

  it("PUT 200 brings the added person's label", () => {
    const s0 = loaded();
    const s1 = viewReducer(s0, { type: "internal/optimistic", rfiId: "a", key: "nya:engr", value: [ES, AZ], base: { value: [ES], version: 1 }, viewGen: s0.viewGen });
    const s = viewReducer(s1, {
      type: "internal/settled", rfiId: "a", key: "nya:engr", viewGen: s0.viewGen,
      result: { value: [ES, AZ], version: 2, internalPeople: { [ES]: entry("Eleanor Siow (ES)", "ES"), [AZ]: entry("Ana Zhou (AZ)", "AZ") } },
    });
    expect(shown(s)).toBe("Eleanor Siow (ES); Ana Zhou (AZ)");
  });

  it("409 brings their value's labels", () => {
    const s0 = loaded();
    const s = viewReducer(s0, {
      type: "internal/conflict", rfiId: "a", key: "nya:engr", viewGen: s0.viewGen,
      current: { value: [AZ], version: 5 },
      people: { [AZ]: entry("Ana Zhou (AZ)", "AZ", "inactive") },
    });
    expect(shown(s)).toBe("Ana Zhou (AZ) (inactive)");
  });

  it("decision answer (row moved) brings its labels", () => {
    const s0 = loaded();
    const moved = row("b", { decision: "accepted", "nya:engr": [AZ], _internal: { "nya:engr": 1 } });
    const s = viewReducer(s0, {
      type: "decide/settled", rfiId: "b", row: moved, bucket: "items", viewGen: s0.viewGen,
      people: { [AZ]: entry("Ana Zhou (AZ)", "AZ") },
    });
    expect(shown(s, "b")).toBe("Ana Zhou (AZ)");
    expect(shown(s, "a")).toBe("Eleanor Siow (ES)"); // earlier labels kept
  });

  it("a later entry for the same id replaces the earlier one (people/merge after a rename)", () => {
    const s0 = loaded();
    const s = viewReducer(s0, { type: "people/merge", view: "v", people: { [ES]: entry("Eleanor Lim (EL)", "EL", "former") } });
    expect(shown(s)).toBe("Eleanor Lim (EL) (left NYA)");
    // another view's answer never lands here
    const other = viewReducer(s0, { type: "people/merge", view: "w", people: { [ES]: entry("X (X)", "X") } });
    expect(other).toBe(s0);
  });

  it("a merge that changes nothing keeps the data's identity", () => {
    const s0 = loaded();
    const s = viewReducer(s0, { type: "people/merge", view: "v", people: { [ES]: entry("Eleanor Siow (ES)", "ES") } });
    expect(s.data).toBe(s0.data);
  });

  it("a silent reload keeps labels earlier answers brought", () => {
    const s0 = loaded();
    const s1 = viewReducer(s0, { type: "people/merge", view: "v", people: { [AZ]: entry("Ana Zhou (AZ)", "AZ") } });
    const s2 = viewReducer(s1, { type: "load/start", reqId: 2, view: "v", silent: true });
    const s = viewReducer(s2, {
      type: "load/success", reqId: 2,
      data: { items: [row("a", { "nya:engr": [ES, AZ], _internal: { "nya:engr": 3 } })], review: [], rejected: [], internalPeople: { [ES]: entry("Eleanor Siow (ES)", "ES") } },
    });
    expect(shown(s)).toBe("Eleanor Siow (ES); Ana Zhou (AZ)");
  });

  it("a new view starts with its own map", () => {
    const s0 = loaded();
    const s1 = viewReducer(s0, { type: "load/start", reqId: 2, view: "w" });
    const s = viewReducer(s1, { type: "load/success", reqId: 2, data: { items: [], review: [], rejected: [] } });
    expect(s.data.internalPeople).toBeUndefined();
  });

  it("table person cell shows (inactive) through formatCell", () => {
    const field = { key: "nya:engr", type: "nya-person", internal: TEAM };
    const people = { [ES]: entry("Eleanor Siow (ES)", "ES"), [AZ]: entry("Ana Zhou (AZ)", "AZ", "firm_inactive") };
    expect(formatCell([ES, AZ], field, { internalPeople: people })).toBe("Eleanor Siow (ES); Ana Zhou (AZ) (inactive)");
    expect(formatCell([AZ], field, {})).toBe("Unknown person");
  });
});
