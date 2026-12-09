import { describe, it, expect } from "vitest";
import { moveGroups, moveLine, movedToastText, movesPending, movesTitle } from "../tagMoves.js";
import { settingsErrorText } from "../conditionsSetup.js";
import { ApiError } from "../api.js";

const BODY = {
  error: "moves_pending", rfis: 3, views: 2,
  moves: [
    { view: "INC 3", count: 2, rfis: [{ number: "05221", from: "included", to: "review" }, { number: "05461", from: "not listed", to: "included" }], more: 0 },
    { view: "INC 4", count: 1, rfis: [{ number: "00012", from: "review", to: "not listed" }], more: 4 },
  ],
};

describe("tag set save preview words", () => {
  it("reads only a 409 moves_pending", () => {
    expect(movesPending(new ApiError(409, BODY))).toBe(BODY);
    expect(movesPending(new ApiError(409, { error: "stale_settings" }))).toBeNull();
    expect(movesPending(new ApiError(400, BODY))).toBeNull();
  });

  it("titles, lines and groups in plain words", () => {
    expect(movesTitle(BODY)).toBe("3 RFIs would move in 2 views");
    expect(movesTitle({ rfis: 1, views: 1 })).toBe("1 RFI would move in 1 view");
    expect(moveLine(BODY.moves[0].rfis[0])).toBe("RFI 05221: Listed → Needs review");
    expect(moveGroups(BODY)).toEqual([
      { view: "INC 3", count: 2, lines: ["RFI 05221: Listed → Needs review", "RFI 05461: Not listed → Listed"], more: 0 },
      { view: "INC 4", count: 1, lines: ["RFI 00012: Needs review → Not listed"], more: 4 },
    ]);
  });

  it("the toast names the moved counts", () => {
    expect(movedToastText({ rfis: 3, views: 2 })).toBe("Saved. 3 RFIs moved in 2 views.");
    expect(movedToastText({ rfis: 0, views: 0 })).toBe("Saved");
    expect(movedToastText(undefined)).toBe("Saved");
  });

  it("invalid_tag_set lists the server's messages", () => {
    expect(settingsErrorText(new ApiError(422, { error: "invalid_tag_set", messages: ["INC 3: the range must include 3"] })))
      .toBe("These tag sets don't fit a view's rule: INC 3: the range must include 3");
  });
});
