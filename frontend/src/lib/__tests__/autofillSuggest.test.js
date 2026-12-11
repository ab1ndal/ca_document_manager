import { describe, it, expect } from "vitest";
import { dropSuggestions, remainingSuggestions, suggestionLabel } from "../autofill.js";

describe("auto-fill suggestions after a dismiss or a save", () => {
  it("drops dismissed references and files (files by ref)", () => {
    expect(dropSuggestions(["1/S1", "2/S2"], ["1/S1"])).toEqual(["2/S2"]);
    expect(dropSuggestions([{ ref: "a", name: "A" }, { ref: "b", name: "B" }], ["b"])).toEqual([{ ref: "a", name: "A" }]);
    expect(dropSuggestions(undefined, ["x"])).toEqual([]);
  });

  it("keeps only what the saved value still lacks (loose: case, spaces, separators)", () => {
    const text = { type: "text" };
    expect(remainingSuggestions(text, "typed; 1 / s1", ["1/S1", "2/S2"])).toEqual(["2/S2"]);
    expect(remainingSuggestions(text, "a, 2/S2\n1/S1", ["1/S1", "2/S2"])).toEqual([]);
    expect(remainingSuggestions(text, null, ["1/S1"])).toEqual(["1/S1"]);
    const files = { type: "files" };
    expect(remainingSuggestions(files, [{ ref: "a" }], [{ ref: "a" }, { ref: "b" }])).toEqual([{ ref: "b" }]);
  });

  it("names a suggestion: a file by its name, a reference as found", () => {
    expect(suggestionLabel({ ref: "x", name: "SSK-1.pdf" })).toBe("SSK-1.pdf");
    expect(suggestionLabel("6/S7.236")).toBe("6/S7.236");
  });
});
