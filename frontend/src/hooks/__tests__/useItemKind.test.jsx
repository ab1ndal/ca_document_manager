// @vitest-environment jsdom
// The kind context (hooks/useItemKind.js, submittals plan Task 11a).
import { describe, it, expect } from "vitest";
import { renderHook } from "@testing-library/react";
import { ItemKindProvider, useItemKind } from "../useItemKind.js";
import { KIND_UI } from "@/lib/itemKinds";

const withKind = (kind) => ({ children }) => <ItemKindProvider kind={kind}>{children}</ItemKindProvider>;

describe("useItemKind", () => {
  it("reads RFIs outside a provider", () => {
    expect(renderHook(() => useItemKind()).result.current).toBe(KIND_UI.rfi);
  });

  it("reads the provider's kind", () => {
    const { result } = renderHook(() => useItemKind(), { wrapper: withKind("submittal") });
    expect(result.current).toBe(KIND_UI.submittal);
    expect(result.current.nounPlural).toBe("Submittals");
  });

  it("reads an unknown or missing kind as RFIs", () => {
    for (const kind of ["bogus", undefined, null]) {
      expect(renderHook(() => useItemKind(), { wrapper: withKind(kind) }).result.current).toBe(KIND_UI.rfi);
    }
  });
});
