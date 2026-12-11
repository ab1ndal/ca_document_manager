// @vitest-environment jsdom
// The "N days late" tag under the number while the table is filtered to overdue: read from the
// row's own `_daysLate`, in the plain, submittal revision and review round branches.
import React from "react";
import { describe, it, expect, afterEach } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { RfiNumberCell } from "../RFITable.jsx";
import { ItemKindProvider } from "@/hooks/useItemKind";

afterEach(cleanup);

const rfi = (node) => render(<ItemKindProvider kind="rfi">{node}</ItemKindProvider>);
const sub = (node) => render(<ItemKindProvider kind="submittal">{node}</ItemKindProvider>);

describe("RfiNumberCell days late tag", () => {
  it("plain RFI row: tag with the days, none without", () => {
    rfi(<RfiNumberCell value="4487" data={{ id: "r1", number: "4487", _daysLate: 36 }} />);
    expect(screen.getByText("36 days late")).toBeTruthy();
    cleanup();
    rfi(<RfiNumberCell value="4487" data={{ id: "r1", number: "4487" }} />);
    expect(screen.queryByText(/late/)).toBeNull();
  });

  it("one day is singular", () => {
    rfi(<RfiNumberCell value="4487" data={{ id: "r1", _daysLate: 1 }} />);
    expect(screen.getByText("1 day late")).toBeTruthy();
  });

  it("submittal revision row", () => {
    sub(<RfiNumberCell value="033100-01" data={{ id: "s1~2", number: "033100-01", revision: 2, currentRevision: 2, _daysLate: 5 }} />);
    expect(screen.getByText("5 days late")).toBeTruthy();
    cleanup();
    sub(<RfiNumberCell value="033100-01" data={{ id: "s1~2", number: "033100-01", revision: 2, currentRevision: 2 }} />);
    expect(screen.queryByText(/late/)).toBeNull();
  });

  it("review round row", () => {
    const round = { id: "abc~2", rfiId: "abc", round: 2, roundCount: 2, isCurrentRound: true };
    rfi(<RfiNumberCell value="4487" data={{ ...round, _daysLate: 12 }} />);
    expect(screen.getByText("12 days late")).toBeTruthy();
    cleanup();
    rfi(<RfiNumberCell value="4487" data={round} />);
    expect(screen.queryByText(/late/)).toBeNull();
  });
});
