// @vitest-environment jsdom
// "Convert to Person column…" (people-directory Task 5b): every same-name Text column is taken
// and named, the preview reads as sentences, unmatched initials can be added, a stale preview
// re-runs, a left-out column is named, and the done state lists what got no value by RFI number.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ConvertToPersonDialog from "../columns/ConvertToPersonDialog.jsx";
import InternalColumnDialog from "../columns/InternalColumnDialog.jsx";
import { sameNameTextColumns } from "@/lib/convertToPerson";

afterEach(cleanup);

const VIEWS = [{ id: "inc-2", name: "INC 2" }, { id: "inc-3", name: "INC 3" }, { id: "inc-4", name: "INC 4" }];
const INTERNAL = [
  { id: "engr", name: "Engr", type: "text", scope: "view", viewId: "inc-3", version: 1, archivedAt: null },
  { id: "engr-2", name: "ENGR", type: "text", scope: "view", viewId: "inc-2", version: 2, archivedAt: null },
  { id: "engr-3", name: "Engr", type: "text", scope: "view", viewId: "inc-4", version: 1, archivedAt: null },
  { id: "engr-old", name: "Engr", type: "text", scope: "view", viewId: "inc-4", version: 1, archivedAt: "2026-01-01" },
  { id: "hot", name: "Hot", type: "text", scope: "project", viewId: null, version: 1, archivedAt: null },
];
const SOURCES = sameNameTextColumns(INTERNAL, INTERNAL[0], VIEWS);

const PREVIEW = {
  name: "Engr",
  sources: [{ viewName: "INC 2", values: 120 }, { viewName: "INC 3", values: 100 }, { viewName: "INC 4", values: 9 }],
  valuesHash: "h1",
  counts: { matched: 212, matchedInactive: 0, unmatched: 9, ambiguous: 0, conflicting: 3, tooMany: 0, empty: 0 },
  rows: [
    { rfiNumber: "05891", texts: [{ viewName: "INC 2", text: "JB w/ XQ" }], result: "unmatched",
      failedParts: [{ text: "JB", result: "unmatched", viewName: "INC 2" }, { text: "XQ", result: "unmatched", viewName: "INC 2" }] },
    { rfiNumber: "05819", texts: [{ viewName: "INC 2", text: "ES" }, { viewName: "INC 3", text: "JB" }], result: "conflicting" },
  ],
  rowsMore: 0,
  unmatchedTexts: [{ text: "JB", count: 9, looksLikeInitials: true }, { text: "MK", count: 5, looksLikeInitials: true }],
  internalPeople: {},
};

function fakeApi(responses) {
  const queue = [...responses];
  const post = vi.fn(async (path, body) => {
    const next = queue.shift();
    if (typeof next === "function") return next(path, body);
    if (next instanceof Error) throw next;
    return next;
  });
  const get = vi.fn(async () => ({ kept: [{ firmPersonId: "f1", name: "Jo Brown", initials: "JB", jobTitle: "Engineer", onProject: null }], new: [], truncated: false }));
  return { post, get };
}

function refused(body, status = 409) {
  const e = new Error(body.error);
  e.status = status;
  e.body = body;
  return e;
}

async function open(api, over = {}) {
  const props = { open: true, onOpenChange: vi.fn(), api, sources: SOURCES, onConverted: vi.fn(), onOpenArchived: vi.fn(), ...over };
  render(<ConvertToPersonDialog {...props} />);
  await waitFor(() => expect(api.post).toHaveBeenCalled());
  return props;
}

describe("sameNameTextColumns", () => {
  it("takes every live same-name Text column, folded, and names their views", () => {
    expect(SOURCES.map((c) => [c.id, c.viewName])).toEqual([["engr-2", "INC 2"], ["engr", "INC 3"], ["engr-3", "INC 4"]]);
  });
});

describe("ConvertToPersonDialog", () => {
  it("pre-selects every same-name Text column and names them in the sources sentence", async () => {
    const api = fakeApi([PREVIEW]);
    await open(api);
    expect(await screen.findByText("Engr in INC 2, INC 3 and INC 4 become one project-wide Person column. Each RFI keeps one team, shared by every view.")).toBeTruthy();
    const [path, body] = api.post.mock.calls[0];
    expect(path).toBe("/internal-columns/convert-to-person");
    expect(body).toEqual({ columnIds: ["engr-2", "engr", "engr-3"], versions: { "engr-2": 2, engr: 1, "engr-3": 1 } });
  });

  it("reads the preview as sentences and states what Convert does", async () => {
    await open(fakeApi([PREVIEW]));
    await screen.findByText("212 RFIs match a team.");
    expect(screen.getByText("14 values match nobody: JB (9), MK (5).")).toBeTruthy();
    expect(screen.getByText("3 RFIs hold different teams in INC 2, INC 3 and INC 4.")).toBeTruthy();
    expect(screen.getByText(/Creates the Person column “Engr”, writes 212 values, keeps the 12 others in the archived Text columns\. Until you assign their team, the INC 3 log shows their old text with a note\./)).toBeTruthy();
    expect(screen.getByText("JB matches nobody; XQ matches nobody")).toBeTruthy();
    expect(screen.getByText("Different teams in different views")).toBeTruthy();
  });

  it("Add as outside person is prefilled with the initials and previews again", async () => {
    const api = fakeApi([PREVIEW, { id: "p1" }, { ...PREVIEW, unmatchedTexts: [PREVIEW.unmatchedTexts[1]] }]);
    await open(api);
    await screen.findByText("212 RFIs match a team.");
    fireEvent.click(screen.getAllByRole("button", { name: "Add as outside person…" })[0]);
    expect(screen.getByLabelText("Initials").value).toBe("JB");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Jo Brown" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Add and preview again" }));
    });
    expect(api.post.mock.calls[1]).toEqual(["/people", { kind: "outside_person", name: "Jo Brown", company: null, initials: "JB" }, expect.anything()]);
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(3));
    expect(api.post.mock.calls[2][1].confirm).toBeUndefined();
  });

  it("offers Find in the NYA list for initials-like parts", async () => {
    const api = fakeApi([PREVIEW]);
    await open(api);
    await screen.findByText("212 RFIs match a team.");
    fireEvent.click(screen.getAllByRole("button", { name: "Find in the NYA list…" })[0]);
    expect(screen.getByLabelText("Search the NYA list").value).toBe("JB");
    expect(await screen.findByText("Jo Brown")).toBeTruthy();
  });

  it("a stale preview re-runs the preview instead of converting", async () => {
    const api = fakeApi([PREVIEW, refused({ error: "stale_preview" }), { ...PREVIEW, valuesHash: "h2" }]);
    await open(api);
    await screen.findByText("212 RFIs match a team.");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Convert" }));
    });
    expect(api.post.mock.calls[1][1]).toMatchObject({ valuesHash: "h1", confirm: true });
    await waitFor(() => expect(api.post).toHaveBeenCalledTimes(3));
    expect(screen.getByText(/Someone changed a value since this preview/)).toBeTruthy();
  });

  it("a left-out same-name column is named with its view and type", async () => {
    const api = fakeApi([refused({ error: "same_name_column_left_out", columns: [{ name: "Engr", type: "choice", viewName: "INC 5" }] })]);
    await open(api);
    expect(await screen.findByText("Engr in INC 5 (choice) is not part of this conversion. Rename it in that view first, or archive it, then preview again.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Convert" }).disabled).toBe(true);
  });

  it("done state lists unmatched and conflicting RFIs by number with each view's text", async () => {
    const result = { ...PREVIEW, column: { id: "engr-4", name: "Engr", type: "person", convertedFrom: [] } };
    delete result.valuesHash;
    const api = fakeApi([PREVIEW, result]);
    const props = await open(api);
    await screen.findByText("212 RFIs match a team.");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Convert" }));
    });
    expect(await screen.findByText("“Engr” converted")).toBeTruthy();
    expect(screen.getByText("05891")).toBeTruthy();
    expect(screen.getByText("05819")).toBeTruthy();
    expect(screen.getByText("JB w/ XQ")).toBeTruthy();
    expect(props.onConverted).toHaveBeenCalledWith({ column: result.column, sources: SOURCES });
    fireEvent.click(screen.getByRole("button", { name: "Open archived Text columns" }));
    expect(props.onOpenArchived).toHaveBeenCalled();
  });
});

describe("Convert to Person column… in the edit dialog", () => {
  const view = { id: "inc-3", name: "INC 3", visibility: "shared", canEdit: true, version: 1 };
  const edit = (column, onConvert) =>
    render(
      <InternalColumnDialog open onOpenChange={() => {}} mode="edit" column={column} view={view} fieldSource={{ internal: [] }} onSubmit={async () => null} onConvert={onConvert} />
    );

  it("is offered on a Text column when allowed", () => {
    const onConvert = vi.fn();
    edit(INTERNAL[0], onConvert);
    fireEvent.click(screen.getByRole("button", { name: "Convert to Person column…" }));
    expect(onConvert).toHaveBeenCalled();
  });

  it("is not offered on other types, or without the rights", () => {
    edit({ ...INTERNAL[0], type: "number" }, vi.fn());
    expect(screen.queryByRole("button", { name: "Convert to Person column…" })).toBeNull();
    cleanup();
    edit(INTERNAL[0], null);
    expect(screen.queryByRole("button", { name: "Convert to Person column…" })).toBeNull();
  });
});
