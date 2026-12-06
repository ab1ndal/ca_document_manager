import { createContext, createElement, useContext } from "react";
import { DEFAULT_KIND, kindUi } from "@/lib/itemKinds";

// The document kind the page shows ("rfi" | "submittal"). Outside a provider: RFIs, so a
// screen that is not kind-aware yet keeps today's words.
const ItemKindContext = createContext(DEFAULT_KIND);

/** Gives every screen under it the kind's words (`useItemKind()`); unknown kinds read as RFIs. */
export function ItemKindProvider({ kind, children }) {
  return createElement(ItemKindContext.Provider, { value: kind ?? DEFAULT_KIND }, children);
}

/** The current kind's `KIND_UI` record. */
export function useItemKind() {
  return kindUi(useContext(ItemKindContext));
}
