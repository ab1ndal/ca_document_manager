import { describe, it, expect } from "vitest";
import { viewReducer, initialViewState } from "../viewState.js";

const K = "nya:ref";
function loaded() {
  const s = viewReducer(initialViewState, { type: "load/start", reqId: 1, view: "v" });
  return viewReducer(s, {
    type: "load/success",
    reqId: 1,
    data: {
      items: [{ id: "a", [K]: "typed", _internal: { [K]: 1 }, _suggest: { [K]: ["1/S1", "2/S2"] } }, { id: "b" }],
      review: [],
      rejected: [],
    },
  });
}

describe("auto-fill suggestions in the view state", () => {
  it("a dismiss drops those values from the row's suggestions only", () => {
    const s0 = loaded();
    const s = viewReducer(s0, { type: "suggest/dismissed", rfiId: "a", key: K, values: ["1/S1"] });
    expect(s.data.items[0]._suggest[K]).toEqual(["2/S2"]);
    expect(s.data.items[1]).toBe(s0.data.items[1]);
    const t = viewReducer(s, { type: "suggest/dismissed", rfiId: "a", key: K, values: ["2/S2"] });
    expect(t.data.items[0]._suggest?.[K]).toBeUndefined();
  });

  it("a saved value holding a suggestion drops it (the +N add is a normal save)", () => {
    const s0 = loaded();
    const s = viewReducer(s0, {
      type: "internal/settled", rfiId: "a", key: K, viewGen: s0.viewGen, result: { value: "typed; 1/S1", version: 2 },
    });
    expect(s.data.items[0]._suggest[K]).toEqual(["2/S2"]);
  });
});
