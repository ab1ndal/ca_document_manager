// @vitest-environment jsdom
// Managers' coverage notice: "N RFIs NYA took part in aren't in any view"; Details lists them by
// RFI number, and a number opens that RFI.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import NoticeLine from "../NoticeLine.jsx";
import { buildNotices } from "@/lib/notices";
import { unlistedText } from "@/lib/viewGroups";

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
  });
});
