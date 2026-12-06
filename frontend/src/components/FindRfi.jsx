import React from "react";
import FindItem, { FindItemResults } from "@/components/FindItem";
import { DEFAULT_KIND } from "@/lib/itemKinds";

/** The RFI find box and its results list (FindItem with the RFI words). */
export function FindRfiResults(props) {
  return <FindItemResults {...props} kind={DEFAULT_KIND} />;
}

export default function FindRfi(props) {
  return <FindItem {...props} kind={DEFAULT_KIND} />;
}
