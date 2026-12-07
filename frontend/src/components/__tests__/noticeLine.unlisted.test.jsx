// @vitest-environment jsdom
// Managers' coverage notice: "N RFIs NYA took part in aren't in any view"; Details lists them by
// RFI number, and a number opens that RFI.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import NoticeLine from "../NoticeLine.jsx";
import { buildNotices } from "@/lib/notices";
import { UNLISTED_FAILED_TEXT, unlistedText } from "@/lib/viewGroups";

afterEach(cleanup);

const unlisted = { count: 2, rfis: [{ id: "a", number: "00012", title: "Slab edge" }, { id: "b", number: "00040", title: "" }] };

describe("unlisted RFIs notice", () => {
  it("words", () => {
    expect(unlistedText(1)).toBe("1 RFI NYA took part in isn't in any view");
    expect(unlistedText(2)).toBe("2 RFIs NYA took part in aren't in any view");
    expect(buildNotices({ unlisted: { count: 0, rfis: [] } })).toEqual([]);
    expect(buildNotices({ unlisted: null })).toEqual([]);
    const [n] = buildNotices({ unlisted });
    expect([n.key, n.text, n.attention, n.rfis.map((r) => r.number)]).toEqual(["unlisted", unlistedText(2), false, ["00012", "00040"]]);
  });

  it("lists them by number in Details; a number opens the RFI", () => {
    const onOpenRfi = vi.fn();
    render(<NoticeLine notices={buildNotices({ unlisted })} onOpenRfi={onOpenRfi} />);
    expect(screen.getByRole("status").textContent).toContain(unlistedText(2));
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    const list = screen.getByRole("list", { name: unlistedText(2) });
    expect(list.textContent).toContain("RFI 00012");
    fireEvent.click(screen.getByRole("button", { name: "RFI 00040" }));
    expect(onOpenRfi).toHaveBeenCalledWith(unlisted.rfis[1]);
    expect(list.textContent).not.toContain("more");
  });

  it("says how many the capped list left out", () => {
    const [n] = buildNotices({ unlisted: { ...unlisted, count: 205 } });
    expect([n.text, n.more]).toEqual([unlistedText(205), 203]);
    render(<NoticeLine notices={[n]} onOpenRfi={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Details" }));
    expect(screen.getByRole("list", { name: unlistedText(205) }).textContent).toContain("and 203 more");
  });

  it("a failed check is a quiet line, not silence", () => {
    const [n] = buildNotices({ unlisted: { failed: true } });
    expect([n.key, n.text, n.attention]).toEqual(["unlistedFailed", UNLISTED_FAILED_TEXT, false]);
    expect(UNLISTED_FAILED_TEXT).toBe("Couldn't check RFIs outside views");
  });
});
